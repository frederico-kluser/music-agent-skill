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
from .wavio import WavError, read_metadata, read_wav, write_wav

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
    return measure_loudness_target(wav_path, target_lufs=-16.0, true_peak=-1.5, lowpass_hz=lowpass_hz)


def _finite_float(value: Any) -> float | None:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def measure_loudness_target(
    wav_path: Path,
    *,
    target_lufs: float = -16.0,
    true_peak: float = -1.5,
    lra: float = 11.0,
    lowpass_hz: float | None = None,
) -> dict[str, Any]:
    """Mede loudness com os mesmos alvos que serão aplicados (não um alvo fixo)."""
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
            f"{pre}loudnorm=I={target_lufs}:TP={true_peak}:LRA={lra}:print_format=json",
            "-f",
            "null",
            "-",
        ],
        timeout=240,
    )
    stats = _parse_loudnorm_stats(result.stderr)
    if not stats:
        return {"available": False, "reason": (result.stderr or "")[-400:]}
    values = {
        "input_i": _finite_float(stats.get("input_i")),
        "input_tp": _finite_float(stats.get("input_tp")),
        "input_lra": _finite_float(stats.get("input_lra")),
        "input_thresh": _finite_float(stats.get("input_thresh")),
        "target_offset": _finite_float(stats.get("target_offset")),
    }
    if any(value is None for value in values.values()):
        return {
            "available": False,
            "silent": True,
            "reason": "material silencioso/curto demais para loudnorm (estatísticas não finitas)",
            "raw": stats,
        }
    return {
        "available": True,
        **values,
        "target_lufs": target_lufs,
        "true_peak": true_peak,
    }


def _peak_fallback(
    in_wav: Path,
    out_wav: Path,
    *,
    true_peak: float,
    reason: str,
    sr: int | None = None,
) -> dict[str, Any]:
    """Normalização por pico quando loudnorm não está disponível ou falha."""
    try:
        audio, sample_rate, info = read_wav(in_wav)
    except WavError as exc:
        return {"available": False, "reason": f"não foi possível ler WAV: {exc}", "fallback": "none"}
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    target = 10.0 ** (float(true_peak) / 20.0)
    if peak <= 1e-9:
        if Path(in_wav).resolve() != Path(out_wav).resolve():
            out_wav.write_bytes(Path(in_wav).read_bytes())
        return {
            "available": False,
            "silent": True,
            "reason": "sinal silencioso; nada a normalizar",
            "fallback": "copy",
        }
    scaled = audio * (target / peak)
    smpl = info.get("smpl") or {}
    loop_start = smpl.get("loop_start")
    loop_end = smpl.get("loop_end")
    write_wav(
        out_wav,
        scaled,
        int(sr or sample_rate),
        loop_start=loop_start,
        loop_end=loop_end,
        cue_markers=True,
    )
    return {
        "available": True,
        "fallback": "peak",
        "reason": reason,
        "gain_db": round(20.0 * math.log10(target / peak), 3),
        "true_peak": true_peak,
        "output": str(out_wav),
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
            return _peak_fallback(in_wav, out_wav, true_peak=true_peak, reason=FFMPEG_ERROR_HINT)
        return {"available": False, "reason": FFMPEG_ERROR_HINT, "fallback": "peak"}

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
            result = _peak_fallback(
                in_wav, out_wav, true_peak=true_peak, reason="estatísticas loudnorm não encontradas"
            )
            result["stderr_tail"] = (pass1.stderr or "")[-400:]
            return result
        return {"available": False, "reason": "estatísticas loudnorm não encontradas"}
    numeric = {
        key: _finite_float(stats.get(key))
        for key in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    }
    if any(value is None for value in numeric.values()):
        if out_wav is not None:
            return _peak_fallback(
                in_wav,
                out_wav,
                true_peak=true_peak,
                reason="loudnorm devolveu estatísticas não finitas (material silencioso/curto)",
                sr=sr,
            )
        return {"available": False, "reason": "estatísticas loudnorm não finitas"}
    stats = {**stats, **{key: value for key, value in numeric.items()}}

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
        result = _peak_fallback(
            in_wav, out_wav, true_peak=true_peak, reason="segunda passada loudnorm falhou", sr=sr
        )
        result["stderr_tail"] = (pass2.stderr or "")[-400:]
        return result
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
        measured = measure_loudness_target(
            in_wav, target_lufs=target_lufs, true_peak=true_peak, lowpass_hz=lowpass_hz
        )
        if measured.get("available"):
            ln_filter = (
                f"{pre}loudnorm=I={target_lufs}:TP={true_peak}:LRA=11:linear=true:"
                f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
                f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
                f"offset={measured['target_offset']}"
            )
        else:
            # Material silencioso/curto não tem estatísticas lineares: aplica a
            # normalização dinâmica do loudnorm em uma passada.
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
    tags_ok = loop_start is None or (
        comments.get("LOOPSTART") == str(int(loop_start))
        and comments.get("LOOPLENGTH") == str(int(loop_length or 0))
    )
    return {
        "available": True,
        "output": str(out_ogg),
        "bytes": out_ogg.stat().st_size,
        "comments": comments,
        "loop_tags_ok": tags_ok,
        "loudness": measured,
    }


# ---------------------------------------------------------------------------
# Detecção de loop (para faixas neurais sem grade de compassos)
# ---------------------------------------------------------------------------


def _onset_envelope(mono: np.ndarray, sr: int, hop: int = 512, win: int = 2048) -> tuple[np.ndarray, float]:
    """Envelope de ataques por fluxo espectral (numpy puro, sem scipy)."""
    mono = np.asarray(mono, dtype=np.float32)
    if len(mono) < win * 2:
        return np.zeros(1, dtype=np.float32), sr / hop
    frames = 1 + (len(mono) - win) // hop
    window = np.hanning(win).astype(np.float32)
    flux = np.zeros(frames, dtype=np.float32)
    chunk = 256
    for start in range(0, frames, chunk):
        end = min(frames, start + chunk)
        block = np.empty((end - start, win // 2 + 1), dtype=np.float32)
        for row, frame in enumerate(range(start, end)):
            windowed = mono[frame * hop : frame * hop + win]
            # janela sempre completa: frames são calculados para isso.
            block[row] = np.abs(np.fft.rfft(windowed * window))[: win // 2 + 1]
        diff = np.diff(block, axis=0, prepend=block[:1])
        positive = np.maximum(diff, 0.0).sum(axis=1)
        flux[start:end] = positive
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
        return [{"start": 0, "end": len(mono) - 1, "score": 0.1, "reliable": False, "reason": "faixa curta"}]

    env, frame_rate = _onset_envelope(mono, sr)
    if len(env) < 8:
        return [{"start": 0, "end": len(mono) - 1, "score": 0.1, "reliable": False, "reason": "sem ataques"}]

    ac = np.correlate(env, env, mode="full")[len(env) - 1 :]
    if ac[0] > 0:
        ac = ac / ac[0]
    lag_min = max(2, int(min_seconds * frame_rate))
    lag_max = min(len(env) - 2, int(max_seconds * frame_rate))
    # Pelo menos ~16 posições de início para a busca não degenerar.
    lag_max = min(lag_max, len(env) - 16)
    if lag_max <= lag_min + 2:
        return [{"start": 0, "end": len(mono) - 1, "score": 0.1, "reliable": False, "reason": "sem lag válido"}]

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
            # Janela SEMPRE de 4096 frames (com padding), para que duas janelas
            # tenham a mesma dimensão; perto do fim a janela antiga encolhia e a
            # comparação estourava com ValueError.
            chunk = np.zeros(4096, dtype=np.float32)
            available = mono[start_sample : start_sample + 4096]
            if available.size:
                chunk[: available.size] = available
            magnitude = np.abs(np.fft.rfft(chunk * np.hanning(4096)))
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
            # lag_seconds já foi validado contra min_seconds no início do laço.
            best["reliable"] = bool(best["score"] >= 0.35)
            candidates.append(best)

    if not candidates:
        return [{"start": 0, "end": len(mono) - 1, "score": 0.1, "reliable": False, "reason": "sem candidato"}]

    # Refina para zero crossing (evita clique no corte).
    for candidate in candidates:
        start = int(candidate["start"])
        end = int(candidate["end"])
        candidate["start"] = _snap_zero_crossing(mono, start, sr, direction="forward")
        candidate["end"] = _snap_zero_crossing(mono, end, sr, direction="backward")
        if candidate["end"] <= candidate["start"]:
            continue
        candidate["end_inclusive"] = int(candidate["end"])
        candidate["end_exclusive"] = int(candidate["end"]) + 1
        candidate["length_samples"] = candidate["end_exclusive"] - int(candidate["start"])
        candidate["length_seconds"] = round(candidate["length_samples"] / sr, 3)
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
    mono = np.asarray(mono, dtype=np.float32)
    if end <= start + 8 or len(mono) < 16 or start < 0 or end >= len(mono):
        return 1.0
    # O salto audível é da ÚLTIMA amostra do loop (end é inclusivo) para a
    # PRIMEIRA amostra reproduzida (start). Também avaliamos a entrada no loop
    # (intro -> start), que a métrica antiga ignorava.
    jump_loop = abs(float(mono[end]) - float(mono[start]))
    jump_entry = abs(float(mono[start]) - float(mono[max(0, start - 1)]))
    jump = max(jump_loop, jump_entry)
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
    reliable = [candidate for candidate in candidates if candidate.get("reliable")]
    return {
        "path": str(wav_path),
        "sample_rate": sr,
        "duration": info.get("duration"),
        "candidates": candidates,
        "best": reliable[0] if reliable else None,
        "reliable": bool(reliable),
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
    stereo = np.nan_to_num(np.asarray(stereo, dtype=np.float32))
    mono = np.mean(stereo, axis=1)
    peak = float(np.max(np.abs(stereo))) if stereo.size else 0.0
    # RMS estéreo = potência média dos canais; a média mono pode cancelar um
    # par em oposição de fase e reportar silêncio falso.
    if stereo.size:
        rms = float(np.sqrt(float(np.mean(np.square(stereo, dtype=np.float64)))))
    else:
        rms = 0.0
    clipping = int(np.count_nonzero(np.abs(stereo) >= 0.999))
    # Espectro de potência: a largura espectral ponderada pela magnitude sofria
    # influência dos lóbulos laterais da janela (mudava com a duração).
    spectrum = np.abs(np.fft.rfft(mono * np.hanning(len(mono)))) ** 2 if len(mono) > 16 else np.zeros(1)
    freqs = np.fft.rfftfreq(max(len(mono), 1), d=1.0 / sr)
    weight = float(spectrum.sum())
    centroid = float((freqs * spectrum).sum() / weight) if weight > 0 else 0.0
    # Variância ponderada pela magnitude: sqrt(sum(w*(f-centro)^2)/sum(w)).
    if weight > 0:
        bandwidth = float(np.sqrt(float((spectrum * (freqs - centroid) ** 2).sum()) / weight))
    else:
        bandwidth = 0.0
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
        "dc_offset": round(float(np.max(np.abs(np.mean(stereo, axis=0)))), 6),
        "duration_seconds": round(len(mono) / sr, 3),
        "frames": int(len(mono)),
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
    if abs(measured["dc_offset"]) > 0.01:
        score -= 1
        fixes.append("Remova o DC offset (a mixagem está deslocada do zero).")
    score = max(1, min(10, score))
    approved = score >= 7 and not fixes
    measured["loop"] = {"start": loop_start, "end": loop_end}
    measured["format"] = {
        "sample_rate": sr,
        "pcm": smpl is not None,
        "channels": int(info.get("channels", 2)),
        "bits": int(info.get("bits", 16)),
        "frames": int(info.get("frames", measured["frames"])),
    }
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
    loop_start: int | None = None,
    loop_end: int | None = None,
) -> Path:
    """Trecho limitado para o crítico ouvir, incluindo a emenda do loop.

    Para faixas com loop, o trecho é ``[cauda][início do loop]``: o crítico
    escuta o retorno que o jogador ouvirá. Para one-shot, é o início da faixa.
    Sem FFmpeg, grava um WAV PCM curto em vez de enviar o arquivo inteiro.
    """
    audio, sr, info = read_wav(wav_path)
    meta = read_metadata(wav_path)
    smpl = meta.get("smpl") or {}
    if loop_start is None:
        loop_start = smpl.get("loop_start")
    if loop_end is None:
        loop_end = smpl.get("loop_end")
    max_frames = max(1, int(float(max_seconds) * sr))
    total_frames = len(audio)
    parts: list[np.ndarray] = []
    has_loop = (
        loop_start is not None
        and loop_end is not None
        and 0 <= int(loop_start) < int(loop_end) < total_frames
    )
    if has_loop and (int(loop_end) - int(loop_start) + 1) > max_frames * 0.5:
        half = max_frames // 2
        tail_start = max(int(loop_start), int(loop_end) + 1 - half)
        parts.append(audio[tail_start : int(loop_end) + 1])
        parts.append(audio[int(loop_start) : int(loop_start) + half])
    else:
        parts.append(audio[:max_frames])
    excerpt = np.concatenate(parts, axis=0)[:max_frames]
    if len(excerpt) == 0:
        excerpt = np.zeros((min(2048, total_frames), 2), dtype=np.float32)
    state_tmp = state_dir() / "tmp"
    state_tmp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="critic-", dir=str(state_tmp)) as tmp:
        short_wav = Path(tmp) / "excerpt.wav"
        write_wav(short_wav, excerpt, sr)
        ffmpeg = which("ffmpeg")
        if ffmpeg:
            out_mp3.parent.mkdir(parents=True, exist_ok=True)
            result = _run(
                [
                    ffmpeg,
                    "-y",
                    "-hide_banner",
                    "-i",
                    str(short_wav),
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
            if result.returncode == 0 and out_mp3.exists():
                return out_mp3
        fallback = out_mp3.with_suffix(".wav")
        fallback.parent.mkdir(parents=True, exist_ok=True)
        write_wav(fallback, excerpt, sr)
        return fallback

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

    from .resources import repository_root

    if explicit:
        path = Path(explicit).expanduser()
        if path.is_file():
            return path
        return None
    env_path = os.environ.get("MUSIC_AGENT_SOUNDFONT")
    if env_path and Path(env_path).expanduser().is_file():
        return Path(env_path).expanduser()
    candidates: list[Path] = []
    root = repository_root()
    if root is not None:
        for pattern in ("*.sf2", "*.sf3"):
            candidates.extend(sorted((root / "assets" / "soundfonts").glob(pattern)))
    for base in (Path.cwd() / "soundfonts", Path.cwd() / "assets" / "soundfonts"):
        for pattern in ("*.sf2", "*.sf3"):
            candidates.extend(sorted(base.glob(pattern)))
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
    expected_frames: int | None = None,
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
    try:
        audio, actual_sr, info = read_wav(out_wav)
    except WavError as exc:
        return {
            "available": False,
            "reason": f"fluidsynth gerou WAV inválido: {exc}",
            "output": None,
        }
    frames = int(info.get("frames", len(audio)))
    resampled = False
    if expected_frames is not None:
        expected = int(expected_frames)
        if frames < expected:
            audio = np.pad(audio, ((0, expected - frames), (0, 0)))
        elif frames > expected:
            audio = audio[:expected]
        if len(audio) != frames:
            write_wav(out_wav, audio, int(actual_sr))
            frames = len(audio)
        resampled = True
    return {
        "available": True,
        "output": str(out_wav),
        "sample_rate": int(actual_sr),
        "frames": frames,
        "trimmed_or_padded": resampled,
        "soundfont": str(soundfont),
    }


def soundfont_info(path: Path) -> dict[str, Any]:
    """Identidade verificável do SoundFont fornecido pelo usuário (sem baixar)."""
    import hashlib

    source = Path(path)
    digest = hashlib.sha256()
    with source.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return {
        "path": str(source),
        "name": source.name,
        "bytes": source.stat().st_size,
        "sha256": digest.hexdigest(),
        "license": "fornecida pelo usuário; verifique a licença da distribuição exata",
    }


# ---------------------------------------------------------------------------
# Caminho temporário de trabalho por execução
# ---------------------------------------------------------------------------


def workdir(prefix: str = "run") -> tempfile.TemporaryDirectory:
    base = state_dir() / "tmp"
    base.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix=prefix + "-", dir=str(base))
