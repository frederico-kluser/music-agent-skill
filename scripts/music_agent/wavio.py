"""Leitura e escrita de WAV PCM com metadados de loop para game engines.

Grava o chunk RIFF ``smpl`` (lido nativamente pelo Godot 4 e pela Unity) e o
chunk ``cue `` (lido pelo Unreal Engine como marcadores de loop). Também lê os
metadados de volta, para que ``selftest`` e ``validate`` provem que o arquivo
saiu correto.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np

PCM = 1
FLOAT = 3

_FOURCC_DATA = 0x61746164  # 'data' little-endian


class WavError(ValueError):
    """WAV inválido ou incompatível."""


def _pad_even(raw: bytearray) -> None:
    if len(raw) % 2:
        raw.append(0)


def _chunk(fourcc: bytes, payload: bytes) -> bytes:
    data = bytearray(fourcc + struct.pack("<I", len(payload)) + payload)
    _pad_even(data)
    return bytes(data)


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
    """Grava WAV PCM 16-bit com loop opcional (``smpl``) e cue markers (``cue``).

    ``loop_end`` é o índice da amostra final (inclusivo), como o Godot espera.
    """
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    audio = _coerce_stereo(samples)
    n_frames, n_channels = audio.shape
    if sr <= 0:
        raise WavError("sample rate inválido")

    if bits != 16:
        raise WavError("apenas PCM 16-bit é suportado para exportação")

    pcm = np.round(audio * 32767.0).astype("<i2")
    raw_data = pcm.tobytes()

    fmt = struct.pack(
        "<HHIIHH",
        PCM,
        n_channels,
        int(sr),
        int(sr) * n_channels * 2,
        n_channels * 2,
        16,
    )

    body = bytearray()
    body.extend(_chunk(b"fmt ", fmt))
    body.extend(_chunk(b"data", raw_data))

    if loop_start is not None:
        start = int(max(0, min(loop_start, n_frames - 1)))
        end = int(loop_end if loop_end is not None else n_frames - 1)
        end = int(max(start + 1, min(end, n_frames - 1)))
        sample_period_ns = int(round(1_000_000_000 / sr))
        smpl_header = struct.pack(
            "<9I",
            0,                  # manufacturer
            0,                  # product
            sample_period_ns,   # sample period (ns)
            60,                 # MIDI unity note
            0,                  # pitch fraction
            0,                  # SMPTE format
            0,                  # SMPTE offset
            1,                  # num sample loops
            0,                  # sampler data size
        )
        loop_struct = struct.pack("<6I", 0, 0, start, end, 0, 0)
        body.extend(_chunk(b"smpl", smpl_header + loop_struct))

        if cue_markers:
            cues = [(1, start), (2, end)]
            cue_payload = struct.pack("<I", len(cues))
            for cue_id, position in cues:
                cue_payload += struct.pack("<6I", cue_id, int(position), _FOURCC_DATA, 0, 0, 0)
            body.extend(_chunk(b"cue ", cue_payload))
            labels = [(1, b"LOOP_START"), (2, b"LOOP_END")]
            adtl = bytearray(struct.pack("<I", len(labels)))
            for cue_id, text in labels:
                payload = struct.pack("<I", cue_id) + text + b"\x00"
                adtl.extend(b"labl" + struct.pack("<I", len(payload)) + payload)
                _pad_even(adtl)
            list_payload = b"adtl" + bytes(adtl)
            body.extend(_chunk(b"LIST", list_payload))

    riff = bytearray(b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE")
    riff.extend(body)
    out.write_bytes(bytes(riff))
    return out


def read_wav(path: str | Path) -> tuple[np.ndarray, int, dict[str, Any]]:
    """Lê um WAV PCM/float e devolve (stereo float32, sample rate, metadados)."""
    raw = Path(path).read_bytes()
    return decode_wav(raw)


def decode_wav(raw: bytes) -> tuple[np.ndarray, int, dict[str, Any]]:
    if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise WavError("não é um arquivo RIFF/WAVE")
    offset = 12
    fmt: dict[str, Any] = {}
    data = b""
    smpl: dict[str, Any] | None = None
    cue_points: list[dict[str, int]] = []
    while offset + 8 <= len(raw):
        fourcc = raw[offset : offset + 4]
        size = struct.unpack_from("<I", raw, offset + 4)[0]
        payload = raw[offset + 8 : offset + 8 + size]
        offset += 8 + size + (size % 2)
        if fourcc == b"fmt " and len(payload) >= 16:
            audio_format, channels, sr, byte_rate, block_align, bits = struct.unpack_from("<HHIIHH", payload, 0)
            fmt = {
                "format": audio_format,
                "channels": channels,
                "sample_rate": sr,
                "byte_rate": byte_rate,
                "block_align": block_align,
                "bits": bits,
            }
        elif fourcc == b"data":
            data = payload
        elif fourcc == b"smpl" and len(payload) >= 60:
            header = struct.unpack_from("<9I", payload, 0)
            loop = struct.unpack_from("<6I", payload, 36)
            smpl = {
                "sample_period_ns": header[2],
                "midi_unity_note": header[3],
                "num_loops": header[7],
                "loop_start": loop[2],
                "loop_end": loop[3],
            }
        elif fourcc == b"cue " and len(payload) >= 4:
            count = struct.unpack_from("<I", payload, 0)[0]
            pos = 4
            for _ in range(min(count, 64)):
                if pos + 24 > len(payload):
                    break
                cue_id, position, _data_id, _chunk_start, _block_start, _sample_offset = struct.unpack_from(
                    "<6I", payload, pos
                )
                cue_points.append({"id": cue_id, "position": position})
                pos += 24
    if not fmt:
        raise WavError("chunk 'fmt ' em falta")
    if not data:
        raise WavError("chunk 'data' em falta")

    channels = int(fmt["channels"])
    bits = int(fmt["bits"])
    audio_format = int(fmt["format"])
    if audio_format == PCM and bits == 16:
        audio = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
    elif audio_format == PCM and bits == 24:
        buf = np.frombuffer(data, dtype=np.uint8)
        triples = buf[: (len(buf) // 3) * 3].reshape(-1, 3).astype(np.int32)
        values = (triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)).astype(np.int32)
        values = np.where(values >= 1 << 23, values - (1 << 24), values)
        audio = (values.astype(np.float32) / float(1 << 23)).astype(np.float32)
    elif audio_format == FLOAT and bits == 32:
        audio = np.frombuffer(data, dtype="<f4").astype(np.float32)
    else:
        raise WavError(f"formato não suportado: format={audio_format} bits={bits}")

    if channels == 2:
        audio = audio.reshape(-1, 2)
    elif channels == 1:
        audio = np.repeat(audio.reshape(-1, 1), 2, axis=1)
    else:
        frames = audio.reshape(-1, channels)
        audio = frames[:, :2]
    info: dict[str, Any] = {
        "sample_rate": int(fmt["sample_rate"]),
        "channels": channels,
        "bits": bits,
        "frames": int(audio.shape[0]),
        "duration": round(audio.shape[0] / float(fmt["sample_rate"]), 6),
        "smpl": smpl,
        "cue_points": cue_points,
    }
    return audio, int(fmt["sample_rate"]), info


def wav_info(path: str | Path) -> dict[str, Any]:
    _, sr, info = read_wav(path)
    info["sample_rate"] = sr
    info["path"] = str(path)
    return info


def loop_seconds(path: str | Path) -> dict[str, Any]:
    """Devolve metadados de loop prontos para o import dock de cada engine."""
    _, sr, info = read_wav(path)
    smpl = info.get("smpl")
    if not smpl:
        return {"has_loop": False, "sample_rate": sr}
    start = int(smpl["loop_start"])
    end = int(smpl["loop_end"])
    # loop_end é INCLUSIVO: a contagem de amostras do loop é end - start + 1.
    length = end - start + 1
    return {
        "has_loop": True,
        "sample_rate": sr,
        "loop_start_samples": start,
        "loop_end_samples": end,
        "loop_length_samples": length,
        "loop_start_seconds": round(start / sr, 6),
        "loop_length_seconds": round(length / sr, 6),
        "rpgmaker_loopstart": start,
        "rpgmaker_looplength": length,
        "godot_loop_offset_seconds": round(start / sr, 6),
        "unity_loop_start_samples": start,
    }


def write_wav_stream(fp: BinaryIO, samples: np.ndarray, sr: int) -> int:
    """Escreve WAV num stream aberto; devolve os bytes escritos (usado em testes)."""
    audio = _coerce_stereo(samples)
    pcm = np.round(audio * 32767.0).astype("<i2").tobytes()
    fmt = struct.pack("<HHIIHH", PCM, audio.shape[1], int(sr), int(sr) * 4, 4, 16)
    body = _chunk(b"fmt ", fmt) + _chunk(b"data", pcm)
    fp.write(b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body)
    return 12 + len(body)
