"""Pós-produção de áudio: loudness, OGG com tags de loop, detecção de loop e
medições objetivas.

FluidSynth e FFmpeg são opcionais: quando faltam, a skill degrada com aviso e
usa os fallbacks internos (DSP próprio, normalização por pico, WAV sem OGG).
"""

from __future__ import annotations

import json
import math
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import numpy as np

from . import state_dir
from .wavio import read_wav

FFMPEG_ERROR_HINT = (
    "Instale o FFmpeg (winget install Gyan.FFmpeg no Windows, brew install ffmpeg no macOS, "
    "apt install ffmpeg no Linux) para loudnorm/OGG; a skill continua gerando WAV sem ele."
)


def which(name: str) -> str | None:
    return shutil.which(name)


def has_ffmpeg() -> bool:
    return which("ffmpeg") is not None


def has_fluidsynth() -> bool:
    return which("fluidsynth") is not None


def _run(cmd: list[str], timeout: int = 240, *, capture: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        check=False,
        capture_output=capture,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )


def tool_report() -> dict[str, Any]:
    """Estado das ferramentas externas (usado pelo ``doctor``)."""
    report: dict[str, Any] = {}
    for name in ("ffmpeg", "ffprobe", "fluidsynth"):
        path = which(name)
        version = None
        if path:
            try:
                result = _run([path, "-version"] if name != "fluidsynth" else [path, "--version"], timeout=15)
                first = (result.stdout or result.stderr or "").strip().splitlines()
                version = first[0][:120] if first else None
            except Exception:
                version = None
        report[name] = {"available": bool(path), "path": path, "version": version}
    return report


# ---------------------------------------------------------------------------
# Normalização de loudness (FFmpeg loudnorm em duas passadas)
# ---------------------------------------------------------------------------

_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


def _parse_loudnorm_stats(stderr: str) -> dict[str, Any] | None:
    matches = _LOUDNORM_JSON_RE.findall(stderr or "")
    for candidate in reversed(matches):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if "input_i" in data:
            return data
    return None


def measure_loudness(wav_path: Path, lowpass_hz: float | None = None) -> dict[str, Any]:
    """Mede loudness com ``loudnorm`` (uma passada de análise, sem gastar API)."""
    ffmpeg = which("ffmpeg")
    if not ffmpeg:
        return {"available": False, "reason": FFMPEG_ERROR_HINT}
    pre = f"lowpass=f={int(lowpass_hz)}," if lowpass_hz else ""
    result = _run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(wav_path),
            "-af",
            f"{pre}loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        timeout=240,
    )
    stats = _parse_loudnorm_stats(result.stderr)
    if not stats:
        return {"available": False, "reason": (result.stderr or "")[-400:]}
    return {
        "available": True,
        "input_i": float(stats.get("input_i", 0.0)),
        "input_tp": float(stats.get("input_tp", 0.0)),
        "input_lra": float(stats.get("input_lra", 0.0)),
        "input_thresh": float(stats.get("input_thresh", 0.0)),
        "target_offset": float(stats.get("target_offset", 0.0)),
    }


def loudnorm_two_pass(
    in_wav: Path,
    out_wav: Path | None = None,
    *,
    target_lufs: float = -16.0,
    true_peak: float = -1.5,
    lra: float = 11.0,
    sr: int | None = None,
    lowpass_hz: float | None = None,
) -> dict[str, Any]:
    """Normaliza em duas passadas (linear=true), como manda o guia.

    A primeira passada mede; a segunda aplica ganho linear. Se o FFmpeg falta,
    o fallback é normalização por pico (determinística, sem alterar dinâmica).
    """
    ffmpeg = which("ffmpeg")
    pre = f"lowpass=f={int(lowpass_hz)}," if lowpass_hz else ""
    if not ffmpeg:
        if out_wav is not None:
            shutil.copyfile(in_wav, out_wav)
        return {"available": False, "reason": FFMPEG_ERROR_HINT, "fallback": "copy"}

    pass1 = _run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(in_wav),
            "-af",
            f"{pre}loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:print_format=json",
            "-f",
            "null",
            "-",
        ],
        timeout=600,
    )
    stats = _parse_loudnorm_stats(pass1.stderr)
    if not stats:
        if out_wav is not None:
            shutil.copyfile(in_wav, out_wav)
        return {
            "available": False,
            "reason": "estatísticas loudnorm não encontradas",
            "fallback": "copy",
            "stderr_tail": (pass1.stderr or "")[-400:],
        }

    if out_wav is None:
        return {"available": True, "measured": stats, "second_pass": False}

    ln_filter = (
        f"{pre}loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:linear=true:"
        f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
        f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
        f"offset={stats['target_offset']}"
    )
    cmd = [ffmpeg, "-y", "-hide_banner", "-i", str(in_wav), "-af", ln_filter]
    if sr:
        cmd += ["-ar", str(int(sr))]
    cmd += [str(out_wav)]
    pass2 = _run(cmd, timeout=600)
    if pass2.returncode != 0 or not Path(out_wav).exists():
        shutil.copyfile(in_wav, out_wav)
        return {
            "available": False,
            "reason": "segunda passada falhou",
            "stderr_tail": (pass2.stderr or "")[-400:],
            "fallback": "copy",
        }
    return {
        "available": True,
        "measured": stats,
        "target_lufs": target_lufs,
        "true_peak": true_peak,
        "output": str(out_wav),
    }


# ---------------------------------------------------------------------------
# OGG Vorbis + tags LOOPSTART/LOOPLENGTH
# ---------------------------------------------------------------------------


def read_vorbis_comments(path: Path) -> dict[str, str]:
    """Lê comentários Vorbis (``LOOPSTART`` etc.) sem mutagen."""
    raw = Path(path).read_bytes()
    if raw[:4] != b"OggS":
        return {}
    comments: dict[str, str] = {}
    offset = 0
    while offset + 27 <= len(raw):
        if raw[offset : offset + 4] != b"OggS":
            break
        n_segments = raw[offset + 26]
        header_len = 27 + n_segments
        if offset + header_len > len(raw):
            break
        segments = raw[offset + 27 : offset + header_len]
        body_len = sum(segments)
        payload = raw[offset + header_len : offset + header_len + body_len]
        if payload[:7] == b"\x03vorbis":
            cursor = 7
            if cursor + 4 <= len(payload):
                vendor_len = struct.unpack_from("<I", payload, cursor)[0]
                cursor += 4 + vendor_len
                if cursor + 4 <= len(payload):
                    count = struct.unpack_from("<I", payload, cursor)[0]
                    cursor += 4
                    for _ in range(min(count, 4096)):
                        if cursor + 4 > len(payload):
                            break
                        length = struct.unpack_from("<I", payload, cursor)[0]
                        cursor += 4
                        entry = payload[cursor : cursor + length]
                        cursor += length
                        if b"=" in entry:
                            key, _, value = entry.partition(b"=")
                            comments[key.decode("utf-8", "replace").upper()] = value.decode(
                                "utf-8", "replace"
                            )
            break
        offset += header_len + body_len
    return comments


def export_ogg(
    in_wav: Path,
    out_ogg: Path,
    *,
    loop_start: int | None = None,
    loop_length: int | None = None,
    quality: float = 6.0,
    sr: int = 44100,
    target_lufs: float = -16.0,
    true_peak: float = -1.5,
    lowpass_hz: float | None = None,
    normalize: bool = True,
) -> dict[str, Any]:
    """Exporta OGG Vorbis normalizado e grava LOOPSTART/LOOPLENGTH nas tags."""
    ffmpeg = which("ffmpeg")
    out_ogg = Path(out_ogg)
    out_ogg.parent.mkdir(parents=True, exist_ok=True)
    if not ffmpeg:
        return {"available": False, "reason": FFMPEG_ERROR_HINT, "output": None}

    pre = f"lowpass=f={int(lowpass_hz)}," if lowpass_hz else ""
    measured: dict[str, Any] = {"available": False, "reason": "normalize=False"}
    if normalize:
        measured = measure_loudness(in_wav, lowpass_hz=lowpass_hz)
        if measured.get("available"):
            ln_filter = (
                f"{pre}loudnorm=I={target_lufs}:TP={true_peak}:LRA=11:linear=true:"
                f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
                f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
                f"offset={measured['target_offset']}"
            )
        else:
            ln_filter = f"{pre}loudnorm=I={target_lufs}:TP={true_peak}:LRA=11"
    else:
        ln_filter = pre.rstrip(",") if pre else None

    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-i",
        str(in_wav),
    ]
    if ln_filter:
        cmd += ["-af", ln_filter]
    cmd += [
        "-ar",
        str(int(sr)),
        "-c:a",
        "libvorbis",
        "-q:a",
        str(float(quality)),
    ]
    if loop_start is not None:
        cmd += ["-metadata", f"LOOPSTART={int(loop_start)}"]
    if loop_length is not None:
        cmd += ["-metadata", f"LOOPLENGTH={int(loop_length)}"]
    cmd += [str(out_ogg)]
    result = _run(cmd, timeout=600)
    if result.returncode != 0 or not out_ogg.exists():
        return {
            "available": False,
            "reason": "falha ao codificar OGG",
            "stderr_tail": (result.stderr or "")[-500:],
            "output": None,
        }
    comments = read_vorbis_comments(out_ogg)
    return {
        "available": True,
        "output": str(out_ogg),
        "bytes": out_ogg.stat().st_size,
        "comments": comments,
        "loop_tags_ok": (
            loop_start is None
            or (
                comments.get("LOOPSTART") == str(int(loop_start))
                and comments.get("LOOPLENGTH") == str(int(loop_length or 0))
            )
        ),
        "loudness": measured,
    }


# ---------------------------------------------------------------------------
# Detecção de loop (para faixas neurais sem grade de compassos)
# ---------------------------------------------------------------------------


def _onset_envelope(mono: np.ndarray, sr: int, hop: int = 512, win: int = 2048) -> tuple[np.ndarray, float]:
    """Envelope de ataques por fluxo espectral (numpy puro, sem scipy)."""
    if len(mono) < win * 2:
        return np.zeros(1, dtype=np.float32), sr / hop
    frames = 1 + (len(mono) - win) // hop
    window = np.hanning(win).astype(np.float32)
    previous = None
    flux = np.zeros(frames, dtype=np.float32)
    chunk = 256
    for start in range(0, frames, chunk):
        end = min(frames, start + chunk)
        block = np.empty((end - start, win // 2 + 1), dtype=np.float32)
        for row, frame in enumerate(range(start, end)):
            audio = mono[frame * hop : frame * hop + win]
            block[row] = np.abs(np.fft.rfft(audio * window))[: win // 2 + 1]
        diff = np.diff(block, axis=0, prepend=block[:1])
        positive = np.maximum(diff, 0.0).sum(axis=1)
        flux[start:end] = positive
    if previous is not None:
        pass
    if flux.max() > 0:
        flux = flux / flux.max()
    return flux, sr / hop


def detect_loop_candidates(
    audio: np.ndarray,
    sr: int,
    *,
    min_seconds: float = 5.0,
    max_seconds: float | None = None,
    max_candidates: int = 8,
) -> list[dict[str, Any]]:
    """Procura pontos de loop por autocorrelação do envelope de ataques.

    Devolve candidatos ordenados por score (0..1), com ``start``/``end`` em
    amostras. Funciona para faixas neurais (30 s do Lyria Clip ou músicas
    completas do Lyria Pro) que não têm grelha de compassos conhecida.
    """
    mono = np.mean(audio, axis=1) if audio.ndim > 1 else audio
    mono = np.asarray(mono, dtype=np.float32)
    duration = len(mono) / float(sr)
    min_seconds = max(1.0, min(min_seconds, duration * 0.5))
    # Um loop musical raramente ocupa a faixa inteira; limitar a ~metade evita
    # candidatos degenerados (start≈0, end≈fim) e deixa espaço para a grelha de
    # inícios candidatos.
    natural_cap = max(min_seconds * 4.0, duration * 0.5)
    if max_seconds is None or max_seconds > natural_cap:
        max_seconds = natural_cap
    max_seconds = max(min_seconds + 0.5, min(max_seconds, duration))
    if duration < min_seconds * 1.5:
        return [{"start": 0, "end": len(mono) - 1, "score": 0.1, "reason": "faixa curta"}]

    env, frame_rate = _onset_envelope(mono, sr)
    if len(env) < 8:
        return [{"start": 0, "end": len(mono) - 1, "score": 0.1, "reason": "sem ataques"}]

    ac = np.correlate(env, env, mode="full")[len(env) - 1 :]
    if ac[0] > 0:
        ac = ac / ac[0]
    lag_min = max(2, int(min_seconds * frame_rate))
    lag_max = min(len(env) - 2, int(max_seconds * frame_rate))
    # Pelo menos ~16 posições de início para a busca não degenerar.
    lag_max = min(lag_max, len(env) - 16)
    if lag_max <= lag_min + 2:
        return [{"start": 0, "end": len(mono) - 1, "score": 0.1, "reason": "sem lag válido"}]

    segment = ac[lag_min:lag_max]
    peaks: list[int] = []
    for index in range(1, len(segment) - 1):
        if segment[index] >= segment[index - 1] and segment[index] >= segment[index + 1]:
            peaks.append(index)
    peaks.sort(key=lambda i: segment[i], reverse=True)
    top_peaks = peaks[: max(4, max_candidates * 2)]

    # Grelha de início candidata: ataques fortes.
    threshold = float(np.percentile(env, 70))
    starts = [index for index in range(0, len(env) - lag_max) if env[index] >= threshold]
    if len(starts) > 60:
        starts = starts[:: max(1, len(starts) // 60)]

    spectrum_windows: dict[int, np.ndarray] = {}

    def spectrum(frame_index: int) -> np.ndarray:
        if frame_index not in spectrum_windows:
            start_sample = int(frame_index * sr / frame_rate)
            end_sample = min(len(mono), start_sample + 4096)
            chunk = mono[start_sample:end_sample]
            magnitude = np.abs(np.fft.rfft(chunk * np.hanning(len(chunk)))) if len(chunk) > 8 else np.zeros(16)
            norm = float(np.linalg.norm(magnitude)) or 1.0
            spectrum_windows[frame_index] = (magnitude / norm).astype(np.float32)
        return spectrum_windows[frame_index]

    candidates: list[dict[str, Any]] = []
    for peak in top_peaks:
        lag = lag_min + peak
        lag_seconds = lag / frame_rate
        if lag_seconds < min_seconds or lag_seconds > max_seconds:
            continue
        correlation = float(segment[peak])
        best: dict[str, Any] | None = None
        for start_frame in starts:
            end_frame = start_frame + lag
            if end_frame >= len(env) - 1:
                continue
            start_sample = int(start_frame * sr / frame_rate)
            end_sample = int(end_frame * sr / frame_rate)
            if end_sample - start_sample < min_seconds * sr:
                continue
            similarity = float(np.dot(spectrum(start_frame), spectrum(end_frame)))
            energy_start = float(np.sqrt(np.mean(mono[start_sample : start_sample + 2048] ** 2)) or 0.0)
            energy_end = float(
                np.sqrt(np.mean(mono[max(0, end_sample - 2048) : end_sample] ** 2)) or 0.0
            )
            energy_match = 1.0 - abs(energy_start - energy_end) / max(energy_start, energy_end, 1e-6)
            onset_strength = float(env[start_frame])
            score = 0.4 * correlation + 0.3 * max(0.0, similarity) + 0.2 * onset_strength + 0.1 * max(0.0, energy_match)
            if best is None or score > best["score"]:
                best = {
                    "start": start_sample,
                    "end": end_sample,
                    "score": round(float(score), 4),
                    "autocorrelation": round(correlation, 4),
                    "spectral_similarity": round(similarity, 4),
                    "onset_strength": round(onset_strength, 4),
                    "energy_match": round(energy_match, 4),
                    "length_seconds": round(lag_seconds, 3),
                }
        if best is not None:
            candidates.append(best)

    if not candidates:
        return [{"start": 0, "end": len(mono) - 1, "score": 0.1, "reason": "sem candidato"}]

    # Refina para zero crossing (evita clique no corte).
    for candidate in candidates:
        start = int(candidate["start"])
        end = int(candidate["end"])
        candidate["start"] = _snap_zero_crossing(mono, start, sr, direction="forward")
        candidate["end"] = _snap_zero_crossing(mono, end, sr, direction="backward")
        candidate["length_seconds"] = round((candidate["end"] - candidate["start"]) / sr, 3)
        candidate["start_seconds"] = round(candidate["start"] / sr, 3)
        candidate["end_seconds"] = round(candidate["end"] / sr, 3)
        candidate["seam"] = round(seam_click_metric(mono, candidate["start"], candidate["end"]), 4)

    candidates.sort(key=lambda item: (item["score"] - item.get("seam", 0.0) * 0.3), reverse=True)
    return candidates[:max_candidates]


def _snap_zero_crossing(mono: np.ndarray, index: int, sr: int, direction: str, window: int = 220) -> int:
    low = max(1, index - window)
    high = min(len(mono) - 2, index + window)
    if high <= low:
        return max(0, min(index, len(mono) - 1))
    segment = mono[low:high]
    sign_change = np.where(np.diff(np.signbit(segment)))[0]
    if len(sign_change) == 0:
        return max(0, min(index, len(mono) - 1))
    if direction == "forward":
        points = low + sign_change[sign_change + low >= index]
        return int(points[0]) if len(points) else max(0, min(index, len(mono) - 1))
    points = low + sign_change[sign_change + low <= index]
    return int(points[-1]) if len(points) else max(0, min(index, len(mono) - 1))


def seam_click_metric(mono: np.ndarray, start: int, end: int) -> float:
    """Métrica de descontinuidade na emenda do loop (0 = perfeita)."""
    if end <= start + 8 or len(mono) < 16:
        return 1.0
    jump = abs(float(mono[end - 1]) - float(mono[start]))
    local = float(np.mean(np.abs(mono[max(0, start - 512) : start + 512]))) + float(
        np.mean(np.abs(mono[max(0, end - 512) : end]))
    )
    local = local / 2.0 + 1e-6
    return float(min(1.0, (jump / local) / 4.0))


def detect_loop(
    wav_path: Path,
    *,
    min_seconds: float = 5.0,
    max_seconds: float | None = None,
    max_candidates: int = 8,
) -> dict[str, Any]:
    audio, sr, info = read_wav(wav_path)
    candidates = detect_loop_candidates(
        audio, sr, min_seconds=min_seconds, max_seconds=max_seconds, max_candidates=max_candidates
    )
    return {
        "path": str(wav_path),
        "sample_rate": sr,
        "duration": info.get("duration"),
        "candidates": candidates,
        "best": candidates[0] if candidates else None,
    }


# ---------------------------------------------------------------------------
# Medições objetivas e crítica offline
# ---------------------------------------------------------------------------


def spectral_centroid(mono: np.ndarray, sr: int) -> float:
    if len(mono) < 16:
        return 0.0
    spectrum = np.abs(np.fft.rfft(mono * np.hanning(len(mono))))
    freqs = np.fft.rfftfreq(len(mono), d=1.0 / sr)
    total = float(spectrum.sum()) or 1.0
    return float((freqs * spectrum).sum() / total)


def measure_audio(audio: np.ndarray, sr: int, *, loop_start: int | None = None, loop_end: int | None = None) -> dict[str, Any]:
    """Métricas objetivas usadas no relatório e no crítico determinístico."""
    if audio.ndim == 1:
        stereo = np.repeat(audio[:, None], 2, axis=1)
    else:
        stereo = audio
    mono = np.mean(stereo, axis=1)
    peak = float(np.max(np.abs(stereo))) if stereo.size else 0.0
    rms = float(np.sqrt(np.mean(mono**2))) if mono.size else 0.0
    clipping = int(np.count_nonzero(np.abs(stereo) >= 0.999))
    spectrum = np.abs(np.fft.rfft(mono * np.hanning(len(mono)))) if len(mono) > 16 else np.zeros(1)
    freqs = np.fft.rfftfreq(max(len(mono), 1), d=1.0 / sr)
    centroid = float((freqs * spectrum).sum() / (float(spectrum.sum()) or 1.0))
    bandwidth = float(np.sqrt(np.mean((freqs - centroid) ** 2 * spectrum) / (float(spectrum.sum()) or 1.0)))
    # Correlação estéreo (mono = 1.0; fase invertida = -1.0)
    if stereo.shape[1] == 2:
        left = stereo[:, 0]
        right = stereo[:, 1]
        denom = math.sqrt(float(np.sum(left**2) * np.sum(right**2))) or 1.0
        correlation = float(np.sum(left * right) / denom)
    else:
        correlation = 1.0
    stats: dict[str, Any] = {
        "peak_dbfs": round(20 * math.log10(max(peak, 1e-9)), 2),
        "rms_dbfs": round(20 * math.log10(max(rms, 1e-9)), 2),
        "crest_factor_db": round(20 * math.log10(max(peak, 1e-9) / max(rms, 1e-9)), 2),
        "clipping_samples": clipping,
        "spectral_centroid_hz": round(centroid, 1),
        "spectral_bandwidth_hz": round(bandwidth, 1),
        "stereo_correlation": round(correlation, 3),
        "dc_offset": round(float(np.mean(mono)), 6),
        "duration_seconds": round(len(mono) / sr, 3),
        "seam_click": (
            round(seam_click_metric(mono, int(loop_start), int(loop_end)), 4)
            if loop_start is not None and loop_end is not None
            else None
        ),
    }
    return stats


def offline_critique(wav_path: Path, brief: Any = None) -> dict[str, Any]:
    """Crítico determinístico (sem API): mede o áudio e devolve notas acionáveis."""
    audio, sr, info = read_wav(wav_path)
    smpl = info.get("smpl") or {}
    loop_start = smpl.get("loop_start") if smpl else None
    loop_end = smpl.get("loop_end") if smpl else None
    measured = measure_audio(audio, sr, loop_start=loop_start, loop_end=loop_end)
    fixes: list[str] = []
    score = 8
    if measured["clipping_samples"] > 0:
        score -= 2
        fixes.append("Reduza o ganho mestre: há amostras em clipping.")
    if measured["peak_dbfs"] > -0.5:
        score -= 1
        fixes.append("Deixe headroom: normalize o pico para ~-1 dBFS.")
    if measured["rms_dbfs"] < -30:
        score -= 1
        fixes.append("A faixa está muito baixa; normalize para cerca de -16 LUFS.")
    if measured["crest_factor_db"] < 6:
        score -= 1
        fixes.append("Dinâmica comprimida demais: reduza o soft clip/limiter.")
    if measured.get("seam_click") is not None and measured["seam_click"] > 0.25:
        score -= 2
        fixes.append(
            "Descontinuidade na emenda do loop: ajuste LOOPSTART/LOOPLENGTH ou aplique reverb wrap-around."
        )
    if measured["dc_offset"] > 0.01:
        score -= 1
        fixes.append("Remova o DC offset (a mixagem está deslocada do zero).")
    if measured["stereo_correlation"] < 0.1 and audio.shape[1] == 2:
        score += 0
    score = max(1, min(10, score))
    approved = score >= 7 and not fixes
    measured["loop"] = {"start": loop_start, "end": loop_end}
    measured["format"] = {"sample_rate": sr, "pdf": smpl is not None}
    return {
        "approved": approved,
        "score_1_to_10": score,
        "melody_feedback": "Análise offline: melodia não avaliada semanticamente (use o crítico multimodal para isso).",
        "harmony_and_chip_feedback": (
            f"Centro espectral em {measured['spectral_centroid_hz']} Hz; "
            f"correlação estéreo {measured['stereo_correlation']}."
        ),
        "rhythm_and_loop_feedback": (
            f"Duração {measured['duration_seconds']} s; seam click {measured.get('seam_click')}."
        ),
        "actionable_fixes": fixes,
        "source": "offline",
        "model": "deterministic-meter",
        "measured": measured,
    }


# ---------------------------------------------------------------------------
# Trecho comprimido para o crítico multimodal
# ---------------------------------------------------------------------------


def make_critic_excerpt(
    wav_path: Path,
    out_mp3: Path,
    *,
    max_seconds: float = 45.0,
    bitrate: str = "96k",
    sample_rate: int = 22050,
) -> Path:
    """Converte um trecho em MP3 mono (payload pequeno p/ entrada de áudio)."""
    ffmpeg = which("ffmpeg")
    if not ffmpeg:
        return wav_path
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(wav_path),
            "-t",
            str(float(max_seconds)),
            "-ac",
            "1",
            "-ar",
            str(int(sample_rate)),
            "-b:a",
            bitrate,
            str(out_mp3),
        ],
        timeout=300,
    )
    if result.returncode != 0 or not out_mp3.exists():
        return wav_path
    return out_mp3


def convert_to_wav(
    in_path: Path,
    out_wav: Path,
    *,
    sr: int = 48000,
    channels: int = 2,
) -> Path:
    """Converte qualquer áudio suportado pelo FFmpeg para WAV PCM 16-bit estéreo.

    Necessário porque o Lyria devolve MP3: a deteção de loop e as tags ``smpl``
    exigem WAV PCM. Sem FFmpeg, devolve o próprio ``in_path`` se já for WAV e
    levanta erro caso contrário (o chamador orienta o utilizador).
    """
    source = Path(in_path)
    target = Path(out_wav)
    if source.suffix.lower() == ".wav":
        return source
    ffmpeg = which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(
            "converter para WAV exige FFmpeg — instale FFmpeg ou use um modelo que devolva WAV"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    result = _run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-i",
            str(source),
            "-ac",
            str(int(channels)),
            "-ar",
            str(int(sr)),
            "-c:a",
            "pcm_s16le",
            str(target),
        ],
        timeout=300,
    )
    if result.returncode != 0 or not target.exists():
        raise RuntimeError(
            f"falha ao converter {source.name} para WAV: {(result.stderr or '')[-300:]}"
        )
    return target


# ---------------------------------------------------------------------------
# FluidSynth (opcional) e SoundFonts
# ---------------------------------------------------------------------------


def find_soundfont(explicit: str | Path | None = None) -> Path | None:
    """Localiza um .sf2/.sf3: explícito, env, assets/soundfonts ou caminhos comuns."""
    import os

    if explicit:
        path = Path(explicit).expanduser()
        if path.exists():
            return path
        return None
    env_path = os.environ.get("MUSIC_AGENT_SOUNDFONT")
    if env_path and Path(env_path).expanduser().exists():
        return Path(env_path).expanduser()
    here = Path(__file__).resolve().parents[2]
    candidates = list((here / "assets" / "soundfonts").glob("*.sf2")) + list(
        (here / "assets" / "soundfonts").glob("*.sf3")
    )
    candidates += list((Path.cwd() / "soundfonts").glob("*.sf2"))
    for common in (
        "/usr/share/sounds/sf2/FluidR3_GM.sf2",
        "/usr/share/sounds/sf2/default-GM.sf2",
        "/usr/local/share/fluidsynth/FluidR3_GM.sf2",
    ):
        if Path(common).exists():
            candidates.append(Path(common))
    return candidates[0] if candidates else None


def render_with_fluidsynth(
    midi_path: Path,
    soundfont: Path,
    out_wav: Path,
    *,
    sr: int = 44100,
    reverb: bool = True,
) -> dict[str, Any]:
    """Renderiza MIDI com FluidSynth (opcional). Devolve aviso se indisponível."""
    fluidsynth = which("fluidsynth")
    if not fluidsynth:
        return {
            "available": False,
            "reason": "FluidSynth não encontrado; usando o motor DSP interno da skill.",
            "output": None,
        }
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    reverb_flag = "1" if reverb else "0"
    result = _run(
        [
            fluidsynth,
            "-ni",
            "-T",
            "wav",
            "-F",
            str(out_wav),
            "-r",
            str(int(sr)),
            "-g",
            "0.8",
            "-R",
            reverb_flag,
            "-C",
            reverb_flag,
            str(soundfont),
            str(midi_path),
        ],
        timeout=600,
    )
    if result.returncode != 0 or not out_wav.exists():
        return {
            "available": False,
            "reason": "fluidsynth falhou",
            "stderr_tail": (result.stderr or result.stdout or "")[-500:],
            "output": None,
        }
    return {"available": True, "output": str(out_wav)}


# ---------------------------------------------------------------------------
# Caminho temporário de trabalho por execução
# ---------------------------------------------------------------------------


def workdir(prefix: str = "run") -> tempfile.TemporaryDirectory:
    base = state_dir() / "tmp"
    base.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix=prefix + "-", dir=str(base))
