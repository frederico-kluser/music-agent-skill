"""Escritor e leitor de MIDI Standard File (SMF tipo 1) sem dependências.

O MIDI exportado descreve **a mesma execução do WAV**:

* ``start_beat``/``duration_beats`` são semínimas e o tempo é
  ``60_000_000 / bpm`` microssegundos por semínima;
* a assinatura de tempo usa o denominador real (6/8 -> ``FF 58 04 06 03 ...``);
* vinheta/one-shot tem uma passagem e o ``End of Track`` depois do último
  evento, conservando a pausa final;
* a versão editável é uma passagem; a versão de trabalho com duas passagens
  (para imprimir a cauda de reverb no FluidSynth) é um arquivo separado e só
  existe quando esse backend é usado.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path
from typing import Any

from .schemas import CompositionBlueprint, TrackScore, quarter_beats_per_bar, total_beats

TPQ = 480


# ---------------------------------------------------------------------------
# Escrita
# ---------------------------------------------------------------------------


def _varlen(value: int) -> bytes:
    """Codifica um delta-time MIDI (variable length quantity)."""
    if value < 0:
        value = 0
    buffer = value & 0x7F
    out = bytearray([buffer])
    value >>= 7
    while value:
        out.insert(0, 0x80 | (value & 0x7F))
        value >>= 7
    return bytes(out)


def _meta(kind: int, payload: bytes) -> bytes:
    return bytes([0xFF, kind]) + _varlen(len(payload)) + payload


def _track_chunk(events: list[tuple[int, int, bytes]], end_tick: int) -> bytes:
    """Serializa eventos e acrescenta ``End of Track`` em ``end_tick``."""
    events.sort(key=lambda item: (item[0], item[1]))
    data = bytearray()
    last_tick = 0
    for tick, _order, payload in events:
        delta = max(0, int(tick) - last_tick)
        data.extend(_varlen(delta))
        data.extend(payload)
        last_tick = int(tick)
    final_tick = max(int(end_tick), last_tick)
    data.extend(_varlen(final_tick - last_tick))
    data.extend(b"\xff\x2f\x00")
    return b"MTrk" + struct.pack(">I", len(data)) + bytes(data)


def _channel_allocation(tracks: list[TrackScore]) -> dict[int, int]:
    """Atribui canais MIDI: somente ``drums`` usa o canal 10 (índice 9).

    Timpani (``percussion``) é afinado e recebe canal/programa melódico.
    """
    allocation: dict[int, int] = {}
    cursor = 0
    for index, track in enumerate(tracks):
        if track.role == "drums":
            allocation[index] = 9
            continue
        if cursor == 9:
            cursor += 1
        allocation[index] = cursor % 16
        cursor += 1
    return allocation


def _time_signature(brief: Any) -> bytes:
    denominator = int(getattr(brief, "beat_unit", 4) or 4)
    if denominator not in (2, 4, 8, 16):
        denominator = 4
    power = int(round(math.log2(denominator)))
    return bytes([max(1, int(brief.beats_per_bar)), power, 24, 8])


def midi_bytes(
    comp: CompositionBlueprint,
    *,
    loop_passes: int = 1,
    allowed_layers: set[str] | None = None,
    repeat_loop_twice: bool | None = None,
) -> bytes:
    """Serializa a composição em SMF tipo 1.

    ``loop_passes`` controla a versão de trabalho (2 = duas voltas do loop).
    ``repeat_loop_twice`` existe só por compatibilidade; one-shot nunca repete.
    """
    brief = comp.brief
    if repeat_loop_twice is not None:
        loop_passes = 2 if repeat_loop_twice else 1
    if brief.loop_type == "one_shot":
        loop_passes = 1
    loop_passes = max(1, int(loop_passes))
    tracks = [
        track
        for track in comp.tracks
        if (allowed_layers is None or track.layer in allowed_layers) and track.notes
    ]
    allocation = _channel_allocation(tracks)
    qpb = quarter_beats_per_bar(brief)
    intro_quarters = float(brief.intro_bars) * qpb
    loop_quarters = float(brief.loop_bars) * qpb
    end_quarters = total_beats(brief) + loop_quarters * (loop_passes - 1)
    end_tick = max(1, int(round(end_quarters * TPQ)))

    chunks: list[bytes] = []
    tempo_events: list[tuple[int, int, bytes]] = []
    tempo_events.append((0, 0, _meta(0x03, brief.title.encode("utf-8", "replace")[:120])))
    microseconds = int(round(60_000_000 / max(1, brief.bpm)))
    tempo_events.append((0, 0, _meta(0x51, microseconds.to_bytes(3, "big"))))
    tempo_events.append((0, 0, _meta(0x58, _time_signature(brief))))
    chunks.append(_track_chunk(tempo_events, end_tick))

    for index, track in enumerate(tracks):
        channel = allocation[index]
        events: list[tuple[int, int, bytes]] = []
        events.append((0, 0, _meta(0x03, track.name.encode("utf-8", "replace")[:120])))
        if channel != 9:
            events.append((0, 0, bytes([0xC0 | channel, int(track.gm_program) & 0x7F])))
        pan = int(round((float(track.pan) + 1.0) * 63.5))
        events.append((0, 0, bytes([0xB0 | channel, 10, max(0, min(127, pan))])))
        events.append((0, 0, bytes([0xB0 | channel, 7, 100])))
        for note in track.notes:
            passes: list[float] = [0.0]
            if loop_passes > 1 and note.start_beat >= intro_quarters - 1e-6:
                passes.extend(loop_quarters * pass_index for pass_index in range(1, loop_passes))
            for offset in passes:
                start = note.start_beat + offset
                end = start + note.duration_beats
                if start >= end_quarters + 1e-6:
                    continue
                on_tick = int(round(start * TPQ))
                off_tick = max(on_tick + 1, int(round(end * TPQ)))
                velocity = max(1, min(127, int(note.velocity)))
                events.append((on_tick, 2, bytes([0x90 | channel, int(note.pitch) & 0x7F, velocity])))
                events.append((off_tick, 1, bytes([0x80 | channel, int(note.pitch) & 0x7F, 0])))
        chunks.append(_track_chunk(events, end_tick))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), TPQ)
    return header + b"".join(chunks)


def write_midi(
    comp: CompositionBlueprint,
    path: str | Path,
    *,
    loop_passes: int = 1,
    allowed_layers: set[str] | None = None,
    repeat_loop_twice: bool | None = None,
) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(
        midi_bytes(
            comp,
            loop_passes=loop_passes,
            allowed_layers=allowed_layers,
            repeat_loop_twice=repeat_loop_twice,
        )
    )
    return out


def write_midi_work(comp: CompositionBlueprint, path: str | Path) -> Path:
    """MIDI de trabalho com duas passagens (só para render com cauda de reverb)."""
    return write_midi(comp, path, loop_passes=2)


def write_midi_stems(comp: CompositionBlueprint, directory: str | Path, stem: str = "theme") -> list[Path]:
    """Escreve um MIDI editável por camada real (nome da camada preservado)."""
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    layers = sorted({track.layer for track in comp.tracks if track.notes})
    if not layers:
        return written
    for layer in layers:
        path = out_dir / f"{stem}_stem_{layer}.mid"
        write_midi(comp, path, loop_passes=1, allowed_layers={layer})
        written.append(path)
    return written


# ---------------------------------------------------------------------------
# Leitura independente (testes não usam o escritor para validar)
# ---------------------------------------------------------------------------


def _read_varlen(raw: bytes, offset: int) -> tuple[int, int]:
    value = 0
    while True:
        if offset >= len(raw):
            raise ValueError("VLQ truncado")
        byte = raw[offset]
        offset += 1
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return value, offset


def parse_smf(raw: bytes) -> dict[str, Any]:
    """Lê o SMF e devolve notas, mapa de tempo, assinatura e fim de cada pista."""
    if len(raw) < 14 or raw[:4] != b"MThd":
        raise ValueError("MThd em falta")
    length, fmt, ntrks, division = struct.unpack_from(">IHHH", raw, 4)
    if length != 6:
        raise ValueError("MThd com tamanho inesperado")
    if division & 0x8000:
        raise ValueError("SMPTE time division não suportado")
    tpq = int(division)
    offset = 8 + length
    tracks: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    tempo_bpm: float | None = None
    time_signature: list[int] | None = None
    for track_index in range(ntrks):
        if offset + 8 > len(raw) or raw[offset : offset + 4] != b"MTrk":
            raise ValueError(f"pista {track_index} sem MTrk")
        size = struct.unpack_from(">I", raw, offset + 4)[0]
        body = raw[offset + 8 : offset + 8 + size]
        offset += 8 + size
        cursor = 0
        tick = 0
        running: int | None = None
        note_ons: dict[tuple[int, int], list[dict[str, Any]]] = {}
        events = 0
        end_tick = 0
        while cursor < len(body):
            delta, cursor = _read_varlen(body, cursor)
            tick += delta
            events += 1
            if cursor >= len(body):
                raise ValueError("evento truncado")
            status = body[cursor]
            if status == 0xFF:
                cursor += 1
                if cursor >= len(body):
                    raise ValueError("meta truncada")
                kind = body[cursor]
                cursor += 1
                meta_len, cursor = _read_varlen(body, cursor)
                payload = body[cursor : cursor + meta_len]
                cursor += meta_len
                if kind == 0x51 and len(payload) == 3:
                    microseconds = int.from_bytes(payload, "big")
                    tempo_bpm = round(60_000_000 / microseconds, 4)
                elif kind == 0x58 and len(payload) >= 2:
                    time_signature = [payload[0], 2 ** payload[1]]
                elif kind == 0x2F:
                    end_tick = tick
                    break
                continue
            if status & 0x80:
                cursor += 1
                running = status
            else:
                if running is None:
                    raise ValueError("running status sem status")
                status = running
            kind = status & 0xF0
            channel = status & 0x0F
            if kind in (0x80, 0x90):
                pitch = body[cursor]
                velocity = body[cursor + 1]
                cursor += 2
                key = (channel, pitch)
                if kind == 0x90 and velocity > 0:
                    note_ons.setdefault(key, []).append(
                        {"track": track_index, "channel": channel, "pitch": pitch, "start": tick, "velocity": velocity}
                    )
                else:
                    pending = note_ons.get(key) or []
                    if pending:
                        start_event = pending.pop(0)
                        start_event["duration"] = tick - start_event["start"]
                        notes.append(start_event)
            elif kind in (0xC0, 0xD0):
                cursor += 1
            elif kind in (0xA0, 0xB0, 0xE0):
                cursor += 2
            else:
                raise ValueError(f"status não suportado: {status:#x}")
        if end_tick == 0:
            end_tick = tick
        tracks.append(
            {
                "track": track_index,
                "events": events,
                "end_tick": end_tick,
                "end_quarter": round(end_tick / tpq, 6),
                "notes": len(notes),
            }
        )
    # notas ainda abertas no EOT são descartadas para duração, mas registradas
    for pending in note_ons.values():
        for start_event in pending:
            start_event["duration"] = 0
            notes.append(start_event)
    return {
        "format": fmt,
        "tracks": ntrks,
        "tpq": tpq,
        "tempo_bpm": tempo_bpm,
        "time_signature": time_signature,
        "notes": notes,
        "tracks_info": tracks,
        "bytes": len(raw),
    }


def parse_headers(raw: bytes) -> dict[str, object]:
    """Validação leve do SMF (usada nos testes/selftest)."""
    if raw[:4] != b"MThd":
        raise ValueError("MThd em falta")
    length, fmt, ntrks, division = struct.unpack_from(">IHHH", raw, 4)
    if length != 6:
        raise ValueError("MThd com tamanho inesperado")
    return {"format": fmt, "tracks": ntrks, "division": division, "bytes": len(raw)}


def channel_count(comp: CompositionBlueprint) -> int:
    return len(_channel_allocation([track for track in comp.tracks if track.notes]))


def layers_in(comp: CompositionBlueprint) -> list[str]:
    return sorted({track.layer for track in comp.tracks})


__all__ = [
    "TPQ",
    "channel_count",
    "layers_in",
    "midi_bytes",
    "parse_headers",
    "parse_smf",
    "write_midi",
    "write_midi_stems",
    "write_midi_work",
]
