"""Escritor de MIDI Standard File (SMF tipo 1) sem dependências externas.

Usado para (a) exportar a partitura simbólica editável para DAWs/trackers e
(b) renderizar 16-bit/temas via FluidSynth quando ele está instalado. Inclui o
truque de *reverb-tail wrap-around*: quando ``repeat_loop_twice`` está ligado, o
loop é escrito duas vezes (``[Intro + Loop1 + Loop2]``) para que a cauda de
reverb da passagem 1 invada naturalmente a passagem 2.
"""

from __future__ import annotations

import struct
from pathlib import Path

from .schemas import STYLE_PROFILE, CompositionBlueprint, TrackScore, total_beats

TPQ = 480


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


def _track_chunk(events: list[tuple[int, int, bytes]]) -> bytes:
    """Serializa eventos (tick, ordem, bytes) num chunk MTrk."""
    events.sort(key=lambda item: (item[0], item[1]))
    data = bytearray()
    last_tick = 0
    for tick, _order, payload in events:
        delta = max(0, int(tick) - last_tick)
        data.extend(_varlen(delta))
        data.extend(payload)
        last_tick = int(tick)
    data.extend(_varlen(0))
    data.extend(b"\xff\x2f\x00")
    return b"MTrk" + struct.pack(">I", len(data)) + bytes(data)


def _channel_allocation(tracks: list[TrackScore]) -> dict[int, int]:
    """Atribui canais MIDI: percussão no 9, melódicos em 0..15."""
    allocation: dict[int, int] = {}
    cursor = 0
    for index, track in enumerate(tracks):
        if track.role in ("drums", "percussion"):
            allocation[index] = 9
            continue
        if cursor == 9:
            cursor += 1
        allocation[index] = cursor % 16
        cursor += 1
    return allocation


def midi_bytes(
    comp: CompositionBlueprint,
    *,
    repeat_loop_twice: bool = True,
    allowed_layers: set[str] | None = None,
) -> bytes:
    """Serializa a composição em SMF tipo 1."""
    brief = comp.brief
    profile = STYLE_PROFILE[brief.style]
    tracks = [
        track
        for track in comp.tracks
        if (allowed_layers is None or track.layer in allowed_layers) and track.notes
    ]
    allocation = _channel_allocation(tracks)

    intro_beats = float(brief.intro_bars * brief.beats_per_bar)
    loop_beats = float(brief.loop_bars * brief.beats_per_bar)
    total = total_beats(brief)

    chunks: list[bytes] = []

    # Pista 0: tempo + compasso + nome da obra
    tempo_events: list[tuple[int, int, bytes]] = []
    microseconds = int(round(60_000_000 / max(1, brief.bpm)))
    tempo_events.append((0, 0, _meta(0x03, brief.title.encode("utf-8", "replace")[:120])))
    tempo_events.append((0, 0, _meta(0x51, struct.pack(">I", microseconds)[1:])))
    # Mapa honesto: numerador = beats_per_bar, denominador = 4 (batida = semínima).
    tempo_events.append(
        (0, 0, _meta(0x58, bytes([max(1, brief.beats_per_bar), 2, 24, 8])))
    )
    chunks.append(_track_chunk(tempo_events))

    for index, track in enumerate(tracks):
        channel = allocation[index]
        events: list[tuple[int, int, bytes]] = []
        events.append((0, 0, _meta(0x03, track.name.encode("utf-8", "replace")[:120])))
        if channel != 9:
            events.append((0, 0, bytes([0xC0 | channel, int(track.gm_program) & 0x7F])))
        pan = int(round((float(track.pan) + 1.0) * 63.5))
        events.append((0, 0, bytes([0xB0 | channel, 10, max(0, min(127, pan))])))
        events.append((0, 0, bytes([0xB0 | channel, 7, 100])))
        if profile["reverb"]:
            events.append((0, 0, bytes([0xB0 | channel, 91, 45])))

        for note in track.notes:
            passes: list[float] = [0.0]
            if repeat_loop_twice and note.start_beat >= intro_beats - 1e-6:
                passes.append(loop_beats)
            for offset in passes:
                start = note.start_beat + offset
                end = start + note.duration_beats
                if start >= total + loop_beats + 1e-6:
                    continue
                on_tick = int(round(start * TPQ))
                off_tick = max(on_tick + 1, int(round(end * TPQ)))
                velocity = max(1, min(127, int(note.velocity)))
                events.append(
                    (on_tick, 2, bytes([0x90 | channel, int(note.pitch) & 0x7F, velocity]))
                )
                events.append(
                    (off_tick, 1, bytes([0x80 | channel, int(note.pitch) & 0x7F, 0]))
                )
        chunks.append(_track_chunk(events))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), TPQ)
    return header + b"".join(chunks)


def write_midi(
    comp: CompositionBlueprint,
    path: str | Path,
    *,
    repeat_loop_twice: bool = True,
    allowed_layers: set[str] | None = None,
) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(
        midi_bytes(comp, repeat_loop_twice=repeat_loop_twice, allowed_layers=allowed_layers)
    )
    return out


def write_midi_stems(comp: CompositionBlueprint, directory: str | Path, stem: str = "theme") -> list[Path]:
    """Escreve um MIDI por camada (``exploration``, ``tension``, ``combat``)."""
    out_dir = Path(directory)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    layers = sorted({track.layer for track in comp.tracks})
    if len(layers) <= 1:
        layers = ["exploration"]
    for layer in layers:
        path = out_dir / f"{stem}_stem_{layer}.mid"
        write_midi(comp, path, repeat_loop_twice=False, allowed_layers={layer})
        written.append(path)
    return written


def parse_headers(raw: bytes) -> dict[str, object]:
    """Validação leve do SMF (usada nos testes/selftest)."""
    if raw[:4] != b"MThd":
        raise ValueError("MThd em falta")
    length, fmt, ntrks, division = struct.unpack_from(">IHHH", raw, 4)
    if length != 6:
        raise ValueError("MThd com tamanho inesperado")
    return {"format": fmt, "tracks": ntrks, "division": division, "bytes": len(raw)}


def channel_count(comp: CompositionBlueprint) -> int:
    return len(_channel_allocation([t for t in comp.tracks if t.notes]))


def layers_in(comp: CompositionBlueprint) -> list[str]:
    return sorted({track.layer for track in comp.tracks})
