"""Leitura, escrita e marcação de WAV com metadados de loop.

Ponto central: **marcar um loop não recodifica o áudio**. O comando
``loop --apply wav`` apenas reescreve os chunks ``smpl``/``cue ``/``LIST adtl``
de um RIFF existente, preservando byte a byte ``fmt ``, ``data``, canais,
bits, taxa e quaisquer chunks desconhecidos. O chunk ``data`` continua com o
mesmo hash PCM.

Convenções de formato:

* ``smpl.loop.end`` é o índice da amostra final **inclusivo**;
* ``cue `` usa ``dwPosition=0`` e ``dwSampleOffset=<amostra>`` (como o Unreal
  e o próprio template da skill documentam);
* ``LIST`` com tipo ``adtl`` contém subchunks ``labl`` — sem um DWORD de
  contagem inventado no meio;
* ``LOOPLENGTH`` do OGG é uma **contagem** (``end - start + 1``).
"""

from __future__ import annotations

import os
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Iterable

import numpy as np

PCM = 1
FLOAT = 3
EXTENSIBLE = 0xFFFE

_FOURCC_DATA = b"data"


class WavError(ValueError):
    """WAV inválido, truncado ou incompatível."""


@dataclass(frozen=True)
class RiffChunk:
    fourcc: bytes
    payload: bytes
    raw: bytes
    offset: int

    @property
    def size(self) -> int:
        return len(self.payload)


# ---------------------------------------------------------------------------
# Utilidades de bytes
# ---------------------------------------------------------------------------


def _pad(payload: bytes) -> bytes:
    return payload + (b"\x00" if len(payload) % 2 else b"")


def _build_chunk(fourcc: bytes, payload: bytes) -> bytes:
    if len(fourcc) != 4:
        raise WavError(f"fourcc inválido: {fourcc!r}")
    return fourcc + struct.pack("<I", len(payload)) + _pad(payload)


def _build_chunks(chunks: Iterable[tuple[bytes, bytes]]) -> bytes:
    body = b"".join(_build_chunk(fourcc, payload) for fourcc, payload in chunks)
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body


def _coerce_stereo(samples: np.ndarray) -> np.ndarray:
    array = np.asarray(samples, dtype=np.float32)
    if array.ndim == 1:
        array = array[:, None]
    if array.ndim != 2:
        raise WavError("amostras devem ser 1-D (mono) ou 2-D (frames, canais)")
    if array.shape[1] == 1:
        array = np.repeat(array, 2, axis=1)
    if array.shape[1] != 2:
        raise WavError(f"esperado 1 ou 2 canais, recebido {array.shape[1]}")
    return np.clip(np.nan_to_num(array), -1.0, 1.0)


def samples_to_pcm16(samples: np.ndarray) -> bytes:
    audio = _coerce_stereo(samples)
    return np.round(audio * 32767.0).astype("<i2").tobytes()


# ---------------------------------------------------------------------------
# Parser RIFF que preserva bytes
# ---------------------------------------------------------------------------


def parse_riff(raw: bytes) -> list[RiffChunk]:
    """Devolve os chunks na ordem original, com os bytes exatos de cada um."""
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise WavError("não é um arquivo RIFF/WAVE")
    declared = struct.unpack_from("<I", raw, 4)[0]
    end = min(len(raw), 8 + declared) if declared else len(raw)
    if end < 12:
        raise WavError("RIFF truncado")
    chunks: list[RiffChunk] = []
    offset = 12
    while offset + 8 <= end:
        fourcc = raw[offset : offset + 4]
        size = struct.unpack_from("<I", raw, offset + 4)[0]
        payload_start = offset + 8
        payload_end = payload_start + size
        if payload_end > len(raw):
            raise WavError(f"chunk {fourcc!r} truncado: {size} bytes declarados")
        payload = raw[payload_start:payload_end]
        padded_end = payload_end + (size % 2)
        raw_end = min(padded_end, len(raw))
        chunks.append(RiffChunk(fourcc=fourcc, payload=payload, raw=raw[offset:raw_end], offset=offset))
        offset = padded_end
    if not chunks:
        raise WavError("RIFF sem chunks")
    return chunks


def _find(chunks: Iterable[RiffChunk], fourcc: bytes) -> RiffChunk | None:
    return next((chunk for chunk in chunks if chunk.fourcc == fourcc), None)


def _find_adtl(chunks: Iterable[RiffChunk]) -> RiffChunk | None:
    return next(
        (chunk for chunk in chunks if chunk.fourcc == b"LIST" and chunk.payload[:4] == b"adtl"),
        None,
    )


def _parse_fmt(payload: bytes) -> dict[str, Any]:
    if len(payload) < 16:
        raise WavError("chunk 'fmt ' curto")
    audio_format, channels, sr, byte_rate, block_align, bits = struct.unpack_from("<HHIIHH", payload, 0)
    fmt = {
        "format": audio_format,
        "channels": int(channels),
        "sample_rate": int(sr),
        "byte_rate": int(byte_rate),
        "block_align": int(block_align),
        "bits": int(bits),
    }
    if audio_format == EXTENSIBLE and len(payload) >= 40:
        fmt["sub_format"] = struct.unpack_from("<H", payload, 24)[0]
    return fmt


def _parse_smpl(payload: bytes) -> dict[str, Any] | None:
    if len(payload) < 36:
        return None
    header = struct.unpack_from("<9I", payload, 0)
    loops: list[dict[str, Any]] = []
    count = int(header[7])
    offset = 36
    for _ in range(min(count, 16)):
        if offset + 24 > len(payload):
            break
        _cue, _type, start, end, fraction, play_count = struct.unpack_from("<6I", payload, offset)
        loops.append(
            {
                "start": int(start),
                "end": int(end),
                "end_inclusive": True,
                "length": int(end) - int(start) + 1,
                "fraction": int(fraction),
                "play_count": int(play_count),
            }
        )
        offset += 24
    return {
        "manufacturer": int(header[0]),
        "product": int(header[1]),
        "sample_period_ns": int(header[2]),
        "midi_unity_note": int(header[3]),
        "num_loops": count,
        "loops": loops,
        "loop_start": loops[0]["start"] if loops else None,
        "loop_end": loops[0]["end"] if loops else None,
    }


def _parse_cue(payload: bytes) -> list[dict[str, Any]]:
    if len(payload) < 4:
        return []
    count = struct.unpack_from("<I", payload, 0)[0]
    cues: list[dict[str, Any]] = []
    offset = 4
    for _ in range(min(count, 256)):
        if offset + 24 > len(payload):
            break
        cue_id, position, data_id, chunk_start, block_start, sample_offset = struct.unpack_from(
            "<II4sIII", payload, offset
        )
        cues.append(
            {
                "id": int(cue_id),
                "position": int(position),
                "data_id": data_id.decode("ascii", "replace").strip("\x00"),
                "chunk_start": int(chunk_start),
                "block_start": int(block_start),
                "sample_offset": int(sample_offset),
                "sample": int(sample_offset),
            }
        )
        offset += 24
    return cues


def _parse_list_adtl(payload: bytes) -> list[dict[str, Any]]:
    if len(payload) < 4 or payload[:4] != b"adtl":
        return []
    entries: list[dict[str, Any]] = []
    offset = 4
    while offset + 8 <= len(payload):
        fourcc = payload[offset : offset + 4]
        size = struct.unpack_from("<I", payload, offset + 4)[0]
        start = offset + 8
        end = min(len(payload), start + size)
        data = payload[start:end]
        if fourcc == b"labl" and len(data) >= 4:
            cue_id = struct.unpack_from("<I", data, 0)[0]
            text = data[4:].split(b"\x00", 1)[0].decode("utf-8", "replace")
            entries.append({"id": int(cue_id), "label": text})
        elif fourcc == b"ltxt" and len(data) >= 12:
            cue_id = struct.unpack_from("<I", data, 0)[0]
            entries.append({"id": int(cue_id), "label": "", "kind": "ltxt"})
        offset = start + size + (size % 2)
    return entries


def _build_smpl(loop_start: int, loop_end: int, sr: int) -> bytes:
    period_ns = int(round(1_000_000_000 / max(1, sr)))
    header = struct.pack(
        "<9I",
        0, 0, period_ns, 60, 0, 0, 0, 1, 0,
    )
    loop = struct.pack("<6I", 1, 0, int(loop_start), int(loop_end), 0, 0)
    return header + loop


def _build_cue(sr: int, markers: list[tuple[int, int, str]]) -> tuple[bytes, bytes]:
    """Constrói ``cue `` e ``LIST adtl`` no layout correto."""
    cue_payload = struct.pack("<I", len(markers))
    labels = bytearray()
    for cue_id, sample, label in markers:
        # dwPosition = 0 (posição em ordem de reprodução não é usada pelo Unreal);
        # dwSampleOffset = amostra real.
        cue_payload += struct.pack("<II4sIII", int(cue_id), 0, _FOURCC_DATA, 0, 0, int(sample))
        text = label.encode("utf-8") + b"\x00"
        labels += b"labl" + struct.pack("<I", 4 + len(text)) + struct.pack("<I", int(cue_id)) + text
        if (4 + len(text)) % 2:
            labels += b"\x00"
    list_payload = b"adtl" + bytes(labels)
    return cue_payload, list_payload


# ---------------------------------------------------------------------------
# Leitura
# ---------------------------------------------------------------------------


def _chunks_from_path(path: str | Path) -> tuple[bytes, list[RiffChunk]]:
    raw = Path(path).read_bytes()
    return raw, parse_riff(raw)


def _audio_from_chunks(chunks: list[RiffChunk], *, stereo: bool = True) -> tuple[np.ndarray, int, dict[str, Any]]:
    fmt_chunk = _find(chunks, b"fmt ")
    data_chunk = _find(chunks, b"data")
    if fmt_chunk is None:
        raise WavError("chunk 'fmt ' em falta")
    if data_chunk is None:
        raise WavError("chunk 'data' em falta")
    fmt = _parse_fmt(fmt_chunk.payload)
    audio_format = int(fmt.get("sub_format") or fmt["format"])
    bits = int(fmt["bits"])
    channels = int(fmt["channels"])
    block_align = int(fmt["block_align"] or channels * max(1, bits // 8))
    if block_align <= 0:
        raise WavError("block_align inválido")
    data = data_chunk.payload
    if len(data) % block_align:
        raise WavError(
            f"chunk 'data' desalinhado: {len(data)} bytes para block_align={block_align}"
        )
    if audio_format == PCM and bits == 16:
        audio = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
    elif audio_format == PCM and bits == 24:
        buf = np.frombuffer(data, dtype=np.uint8)
        triples = buf[: (len(buf) // 3) * 3].reshape(-1, 3).astype(np.int32)
        values = (triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)).astype(np.int32)
        values = np.where(values >= 1 << 23, values - (1 << 24), values)
        audio = (values.astype(np.float32) / float(1 << 23)).astype(np.float32)
    elif audio_format == PCM and bits == 32:
        audio = np.frombuffer(data, dtype="<i4").astype(np.float32) / float(1 << 31)
    elif audio_format == FLOAT and bits == 32:
        audio = np.frombuffer(data, dtype="<f4").astype(np.float32)
    else:
        raise WavError(f"formato não suportado: format={audio_format} bits={bits}")
    frames = len(audio) // channels if channels else 0
    audio = audio[: frames * channels].reshape(-1, channels)
    if stereo:
        if channels == 1:
            audio = np.repeat(audio, 2, axis=1)
        elif channels > 2:
            audio = audio[:, :2]
    smpl = _parse_smpl(_find(chunks, b"smpl").payload) if _find(chunks, b"smpl") else None
    cues = _parse_cue(_find(chunks, b"cue ").payload) if _find(chunks, b"cue ") else []
    adtl = _find_adtl(chunks)
    labels = _parse_list_adtl(adtl.payload) if adtl else []
    label_by_id = {entry["id"]: entry.get("label", "") for entry in labels}
    for cue in cues:
        cue["label"] = label_by_id.get(cue["id"], "")
    info: dict[str, Any] = {
        "sample_rate": int(fmt["sample_rate"]),
        "channels": channels,
        "bits": bits,
        "format": audio_format,
        "block_align": block_align,
        "frames": int(frames),
        "duration": round(frames / float(fmt["sample_rate"]), 6),
        "smpl": smpl,
        "cue_points": cues,
        "labels": labels,
        "chunks": [chunk.fourcc.decode("ascii", "replace") for chunk in chunks],
    }
    if smpl and smpl.get("loop_start") is not None:
        start = int(smpl["loop_start"])
        end = int(smpl["loop_end"])
        info["loop_seconds"] = round((end - start + 1) / float(fmt["sample_rate"]), 6)
    return audio.astype(np.float32), int(fmt["sample_rate"]), info


def read_wav(path: str | Path) -> tuple[np.ndarray, int, dict[str, Any]]:
    """Lê um WAV PCM/float e devolve (stereo float32, sample rate, metadados)."""
    _, chunks = _chunks_from_path(path)
    return _audio_from_chunks(chunks)


def decode_wav(raw: bytes) -> tuple[np.ndarray, int, dict[str, Any]]:
    return _audio_from_chunks(parse_riff(raw))


def wav_info(path: str | Path) -> dict[str, Any]:
    _, sr, info = read_wav(path)
    info["sample_rate"] = sr
    info["path"] = str(path)
    return info


def read_metadata(path: str | Path) -> dict[str, Any]:
    """Lê apenas fmt/loop/cues, sem decodificar o PCM inteiro."""
    raw = Path(path).read_bytes()
    chunks = parse_riff(raw)
    fmt_chunk = _find(chunks, b"fmt ")
    if fmt_chunk is None:
        raise WavError("chunk 'fmt ' em falta")
    fmt = _parse_fmt(fmt_chunk.payload)
    data_chunk = _find(chunks, b"data")
    block_align = int(fmt["block_align"] or max(1, fmt["channels"] * max(1, fmt["bits"] // 8)))
    frames = len(data_chunk.payload) // block_align if data_chunk else 0
    smpl = _parse_smpl(_find(chunks, b"smpl").payload) if _find(chunks, b"smpl") else None
    cues = _parse_cue(_find(chunks, b"cue ").payload) if _find(chunks, b"cue ") else []
    labels_chunk = _find_adtl(chunks)
    labels = _parse_list_adtl(labels_chunk.payload) if labels_chunk else []
    label_by_id = {entry["id"]: entry.get("label", "") for entry in labels}
    for cue in cues:
        cue["label"] = label_by_id.get(cue["id"], "")
    return {
        "path": str(path),
        "sample_rate": int(fmt["sample_rate"]),
        "channels": int(fmt["channels"]),
        "bits": int(fmt["bits"]),
        "format": int(fmt.get("sub_format") or fmt["format"]),
        "frames": int(frames),
        "duration": round(frames / float(fmt["sample_rate"]), 6),
        "smpl": smpl,
        "cue_points": cues,
        "labels": labels,
        "chunks": [chunk.fourcc.decode("ascii", "replace") for chunk in chunks],
    }


def loop_seconds(path: str | Path) -> dict[str, Any]:
    """Metadados de loop prontos para o import dock de cada engine."""
    meta = read_metadata(path)
    sr = int(meta["sample_rate"])
    smpl = meta.get("smpl")
    if not smpl or smpl.get("loop_start") is None:
        return {"has_loop": False, "sample_rate": sr, "frames": int(meta["frames"])}
    start = int(smpl["loop_start"])
    end = int(smpl["loop_end"])
    length = end - start + 1
    return {
        "has_loop": True,
        "sample_rate": sr,
        "frames": int(meta["frames"]),
        "loop_start_samples": start,
        "loop_end_samples": end,
        "loop_end_exclusive": end + 1,
        "loop_length_samples": length,
        "loop_start_seconds": round(start / sr, 9),
        "loop_length_seconds": round(length / sr, 9),
        "rpgmaker_loopstart": start,
        "rpgmaker_looplength": length,
        "godot_loop_offset_seconds": round(start / sr, 9),
        "unity_loop_start_samples": start,
        "inclusive_end": True,
    }


# ---------------------------------------------------------------------------
# Escrita de novos WAVs
# ---------------------------------------------------------------------------


def write_wav(
    path: str | Path,
    samples: np.ndarray,
    sr: int = 44100,
    loop_start: int | None = None,
    loop_end: int | None = None,
    *,
    cue_markers: bool = False,
    bits: int = 16,
) -> Path:
    """Grava um WAV PCM 16-bit novo, com loop opcional e cue markers.

    ``loop_end`` é inclusivo. Diferente de marcar um WAV existente, esta função
    cria o áudio a partir de samples; ela é usada pelo render, não pelo
    ``loop --apply``.
    """
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    audio = _coerce_stereo(samples)
    n_frames = int(audio.shape[0])
    if int(sr) <= 0:
        raise WavError("sample rate inválido")
    if bits != 16:
        raise WavError("apenas PCM 16-bit é suportado para exportação")
    pcm = samples_to_pcm16(audio)
    fmt = struct.pack("<HHIIHH", PCM, 2, int(sr), int(sr) * 4, 4, 16)
    chunks: list[tuple[bytes, bytes]] = [(b"fmt ", fmt), (b"data", pcm)]
    if loop_start is not None:
        start = int(loop_start)
        end = int(loop_end if loop_end is not None else n_frames - 1)
        if start < 0 or end < start or end >= n_frames:
            raise WavError(
                f"loop inválido: start={start} end={end} frames={n_frames} (end inclusivo)"
            )
        chunks.append((b"smpl", _build_smpl(start, end, int(sr))))
        if cue_markers:
            cue_payload, list_payload = _build_cue(
                int(sr),
                [(1, start, "LOOP_START"), (2, end, "LOOP_END")],
            )
            chunks.append((b"cue ", cue_payload))
            chunks.append((b"LIST", list_payload))
    out.write_bytes(_build_chunks(chunks))
    return out


def write_wav_stream(fp: BinaryIO, samples: np.ndarray, sr: int) -> int:
    """Escreve WAV num stream aberto; devolve os bytes escritos."""
    audio = _coerce_stereo(samples)
    pcm = samples_to_pcm16(audio)
    fmt = struct.pack("<HHIIHH", PCM, 2, int(sr), int(sr) * 4, 4, 16)
    body = _build_chunk(b"fmt ", fmt) + _build_chunk(b"data", pcm)
    fp.write(b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body)
    return 12 + len(body)


# ---------------------------------------------------------------------------
# Marcação in-place (sem recodificar)
# ---------------------------------------------------------------------------


def mark_loop_metadata(
    path: str | Path,
    loop_start: int,
    loop_end: int,
    *,
    cue_markers: bool = True,
    out_path: str | Path | None = None,
) -> dict[str, Any]:
    """Adiciona/atualiza ``smpl``, ``cue `` e ``LIST adtl`` sem tocar no PCM.

    Preserva ``fmt ``, ``data`` e chunks desconhecidos byte a byte. Remove
    apenas metadados de loop anteriores (``smpl``, ``cue `` e ``LIST adtl``) e
    regrava o arquivo de forma atômica.
    """
    source = Path(path)
    raw = source.read_bytes()
    chunks = parse_riff(raw)
    audio, sr, info = _audio_from_chunks(chunks, stereo=False)
    n_frames = int(info["frames"])
    start = int(loop_start)
    end = int(loop_end)
    if start < 0 or end < start or end >= n_frames:
        raise WavError(
            f"loop inválido: start={start} end={end} frames={n_frames} (end inclusivo)"
        )
    # Cues alheios (que não sejam os nossos LOOP_START/LOOP_END) são preservados.
    old_cues = _parse_cue(_find(chunks, b"cue ").payload) if _find(chunks, b"cue ") else []
    old_adtl = _find_adtl(chunks)
    old_labels = _parse_list_adtl(old_adtl.payload) if old_adtl else []
    label_by_id = {entry["id"]: entry.get("label", "") for entry in old_labels}
    preserved = [
        cue
        for cue in old_cues
        if label_by_id.get(cue["id"], "") not in ("LOOP_START", "LOOP_END")
        and cue["id"] not in (1, 2)
    ]
    # Mantém a ordem, removendo apenas nossos chunks de loop.
    kept: list[tuple[bytes, bytes]] = []
    for chunk in chunks:
        if chunk.fourcc in (b"smpl", b"cue "):
            continue
        if chunk.fourcc == b"LIST" and chunk.payload[:4] == b"adtl":
            continue
        kept.append((chunk.fourcc, chunk.payload))
    kept.append((b"smpl", _build_smpl(start, end, int(sr))))
    if cue_markers:
        next_id = max([int(cue["id"]) for cue in preserved], default=0) + 1
        cue_payload, list_payload = _build_cue(
            int(sr),
            [(next_id, start, "LOOP_START"), (next_id + 1, end, "LOOP_END")]
            + [
                (int(cue["id"]), int(cue["sample_offset"]), label_by_id.get(cue["id"], ""))
                for cue in preserved
            ],
        )
        kept.append((b"cue ", cue_payload))
        kept.append((b"LIST", list_payload))
    payload = _build_chunks(kept)
    destination = Path(out_path) if out_path is not None else source
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Escrita atômica: nunca deixa o original truncado no meio.
    fd, temp_name = tempfile.mkstemp(prefix=".wav-", suffix=".tmp", dir=str(destination.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, destination)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
    return {
        "path": str(destination),
        "sample_rate": int(sr),
        "frames": n_frames,
        "loop_start": start,
        "loop_end": end,
        "loop_length": end - start + 1,
        "channels": int(info["channels"]),
        "bits": int(info["bits"]),
        "data_preserved": True,
    }


def strip_loop_metadata(
    path: str | Path, *, out_path: str | Path | None = None
) -> dict[str, Any]:
    """Remove ``smpl``/``cue``/``LIST adtl`` sem recodificar o áudio."""
    source = Path(path)
    chunks = parse_riff(source.read_bytes())
    kept: list[tuple[bytes, bytes]] = []
    for chunk in chunks:
        if chunk.fourcc in (b"smpl", b"cue "):
            continue
        if chunk.fourcc == b"LIST" and chunk.payload[:4] == b"adtl":
            continue
        kept.append((chunk.fourcc, chunk.payload))
    destination = Path(out_path) if out_path is not None else source
    destination.write_bytes(_build_chunks(kept))
    return {"path": str(destination), "data_preserved": True}


def data_sha256(path: str | Path) -> str:
    """SHA-256 do payload do chunk ``data`` (prova de que não houve recodificação)."""
    import hashlib

    chunks = parse_riff(Path(path).read_bytes())
    data = _find(chunks, b"data")
    if data is None:
        raise WavError("chunk 'data' em falta")
    return hashlib.sha256(data.payload).hexdigest()


def read_pcm16(path: str | Path) -> tuple[np.ndarray, int]:
    audio, sr, _ = read_wav(path)
    return audio, sr


__all__ = [
    "PCM",
    "FLOAT",
    "RiffChunk",
    "WavError",
    "data_sha256",
    "decode_wav",
    "loop_seconds",
    "mark_loop_metadata",
    "parse_riff",
    "read_metadata",
    "read_pcm16",
    "read_wav",
    "samples_to_pcm16",
    "strip_loop_metadata",
    "wav_info",
    "write_wav",
    "write_wav_stream",
]
