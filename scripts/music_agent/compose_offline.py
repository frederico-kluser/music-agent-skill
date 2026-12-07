"""Compositor determinístico offline (sem LLM).

É a espinha dorsal de três coisas: (a) ``--offline`` / CI sem chave; (b) o
*failsafe* quando o LLM devolve um blueprint inválido depois das reparações; e
(c) o exemplo didático de como preencher o contrato. A música é gerada com
teoria musical clássica: motivo (leitmotiv), deslocamento por graus da escala,
acentos em tons do acorde, baixo e padrões de bateria por arquétipo.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Any

from .qa import chord_tone_pcs, scale_pitch_classes
from .schemas import (
    DRUM_MAP,
    MODES,
    NOTE_RANGES,
    ChordBlock,
    CompositionBlueprint,
    MusicalBrief,
    NoteEvent,
    TrackScore,
    clamp,
    total_beats,
)

#: Padrões rítmicos (início, duração) em batidas, por energia.
RHYTHMS: dict[str, list[list[tuple[float, float]]]] = {
    "calm": [
        [(0.0, 2.0), (2.0, 1.0), (3.0, 1.0)],
        [(0.0, 1.5), (1.5, 1.5), (3.0, 1.0)],
        [(0.0, 1.0), (1.0, 1.0), (2.0, 2.0)],
    ],
    "medium": [
        [(0.0, 1.0), (1.0, 1.0), (2.0, 0.5), (2.5, 0.5), (3.0, 1.0)],
        [(0.0, 0.5), (0.5, 0.5), (1.0, 1.0), (2.0, 1.0), (3.0, 1.0)],
        [(0.0, 1.0), (1.5, 0.5), (2.0, 1.0), (3.0, 0.5), (3.5, 0.5)],
    ],
    "energetic": [
        [(0.0, 0.5), (0.5, 0.5), (1.0, 1.0), (2.0, 0.5), (2.5, 0.5), (3.0, 0.5), (3.5, 0.5)],
        [(0.0, 0.5), (0.5, 0.5), (1.0, 0.5), (1.5, 0.5), (2.0, 0.5), (2.75, 0.25), (3.0, 1.0)],
        [(0.0, 1.0), (1.0, 0.5), (1.5, 0.5), (2.0, 0.5), (2.5, 0.5), (3.0, 0.5), (3.5, 0.5)],
    ],
    # Boss final/urgência: semicolcheias contínuas para transmitir adrenalina.
    "frantic": [
        [(0.0, 0.25), (0.25, 0.25), (0.5, 0.25), (0.75, 0.25), (1.0, 0.5),
         (1.5, 0.25), (1.75, 0.25), (2.0, 0.25), (2.25, 0.25), (2.5, 0.5), (3.0, 0.5), (3.5, 0.5)],
        [(0.0, 0.5), (0.5, 0.25), (0.75, 0.25), (1.0, 0.25), (1.25, 0.25), (1.5, 0.5),
         (2.0, 0.25), (2.25, 0.25), (2.5, 0.25), (2.75, 0.25), (3.0, 0.5), (3.5, 0.5)],
        [(0.0, 0.25), (0.25, 0.25), (0.5, 0.5), (1.0, 0.25), (1.25, 0.25), (1.5, 0.5),
         (2.0, 0.5), (2.5, 0.25), (2.75, 0.25), (3.0, 0.25), (3.25, 0.25), (3.5, 0.5)],
    ],
}

#: Energia por modo (usado para escolher ritmo/densidade).
MODE_ENERGY: dict[str, str] = {
    "major": "medium",
    "minor": "energetic",
    "dorian": "medium",
    "phrygian": "medium",
    "lydian": "calm",
    "mixolydian": "medium",
    "harmonic_minor": "calm",
    "phrygian_dominant": "frantic",
    "locrian": "calm",
    "pentatonic_minor": "energetic",
}


def _seed(brief: MusicalBrief) -> int:
    material = f"{brief.title}|{brief.style}|{brief.bpm}|{brief.mode}|{brief.root_midi_pc}".lower()
    return int(hashlib.sha1(material.encode("utf-8")).hexdigest()[:12], 16)


@dataclass
class _Harmony:
    brief: MusicalBrief
    bars: int
    energy: str

    def symbol_for_bar(self, bar: int) -> str:
        progression = self.brief.chord_progression or ["I"]
        if self.brief.intro_bars and bar < self.brief.intro_bars:
            return progression[0]
        loop_bar = bar - self.brief.intro_bars
        return progression[max(0, loop_bar) % len(progression)]

    def tones_for_bar(self, bar: int) -> list[int]:
        symbol = self.symbol_for_bar(bar)
        pcs = sorted(chord_tone_pcs(symbol, self.brief.root_midi_pc, self.brief.mode))
        if not pcs:
            root = self.brief.root_midi_pc
            intervals = MODES.get(self.brief.mode, MODES["major"])
            pcs = sorted({(root + intervals[0]) % 12, (root + intervals[2]) % 12, (root + intervals[4]) % 12})
        return pcs

    def root_for_bar(self, bar: int) -> int:
        symbol = self.symbol_for_bar(bar)
        pcs = self.tones_for_bar(bar)
        if symbol and pcs:
            return pcs[0]
        return self.brief.root_midi_pc


def _nearest_pitch_with_pc(pc: int, target: int) -> int:
    """Pitch MIDI mais próximo de ``target`` cuja classe é ``pc``."""
    base = target - (target % 12) + (pc % 12)
    candidates = [base - 12, base, base + 12]
    return min(candidates, key=lambda pitch: (abs(pitch - target), pitch))


def _fit_range(pitch: int, low: int, high: int) -> int:
    while pitch < low:
        pitch += 12
    while pitch > high:
        pitch -= 12
    return int(pitch)


def _voicing(brief: MusicalBrief, bar: int, harmony: _Harmony, count: int, center: int) -> list[int]:
    """Escolhe ``count`` notas do acorde perto de ``center`` (sem duplicar classes)."""
    pcs = harmony.tones_for_bar(bar)
    chosen: list[int] = []
    used: set[int] = set()
    for index, pc in enumerate(pcs * 2):
        pitch = _nearest_pitch_with_pc(pc, center + (index % 2) * 12)
        pitch = _fit_range(pitch, *NOTE_RANGES["pad"])
        if pitch % 12 in used:
            pitch += 12
            pitch = int(clamp(pitch, 24, 108))
        if pitch % 12 in used:
            continue
        used.add(pitch % 12)
        chosen.append(pitch)
        if len(chosen) >= count:
            break
    return sorted(chosen)


def _melody(
    brief: MusicalBrief,
    harmony: _Harmony,
    rng: random.Random,
    *,
    octave: int,
    role: str,
    layer: str,
    name: str,
    offset_beats: float = 0.0,
    density_bias: float = 1.0,
) -> TrackScore:
    """Melodia principal com motivo, graus da escala e acentos em tons do acorde."""
    total = total_beats(brief)
    bpb = brief.beats_per_bar
    bars = int(brief.intro_bars + brief.loop_bars)
    energy = harmony.energy
    scale_pcs = sorted(scale_pitch_classes(brief.root_midi_pc, brief.mode))
    # Notas da escala em duas oitavas para o contorno.
    base_octave = octave
    scale_pitches: list[int] = []
    for octave_index in range(base_octave - 1, base_octave + 2):
        for pc in scale_pcs:
            pitch = 12 * (octave_index + 1) + pc
            if 24 <= pitch <= 108:
                scale_pitches.append(pitch)
    scale_pitches = sorted(set(scale_pitches))
    if not scale_pitches:
        scale_pitches = [60]

    low, high = NOTE_RANGES.get(role, (45, 96))
    if brief.style in ("nes_8bit", "gb_8bit") and role == "lead":
        low, high = 48, 93

    current = _fit_range(
        _nearest_pitch_with_pc(harmony.root_for_bar(0), 12 * (base_octave + 1)), low, high
    )
    notes: list[NoteEvent] = []
    motif = list(brief.leitmotif_intervals) or [0, 4, 7, 12]
    phrase = 0
    for bar in range(bars):
        bar_start = bar * bpb
        intro = bar < brief.intro_bars
        if intro:
            pattern = RHYTHMS["calm"][(bar + phrase) % len(RHYTHMS["calm"])]
            if bar == 0:
                # Intro estabelece o motivo com 3 notas (não uma nota longa e
                # vazia, que soa desconectada do resto — apontado pelo crítico).
                pattern = [(0.0, 1.0), (1.0, 1.0), (2.0, float(max(1, bpb - 2)))]
        else:
            pool = RHYTHMS[energy]
            pattern = pool[(bar + phrase) % len(pool)]
        if density_bias < 0.9 and not intro:
            pattern = pattern[: max(1, len(pattern) // 2)]
        tones = harmony.tones_for_bar(bar)
        target = _fit_range(_nearest_pitch_with_pc(harmony.root_for_bar(bar), current), low, high)
        # Motivo: nos primeiros compassos de cada frase, segue os intervalos do leitmotiv.
        if bar % 4 == 0 and not intro:
            phrase += 1
        for index, (start, duration) in enumerate(pattern):
            bar_position = bar_start + start
            if bar_position >= total - 1e-6:
                break
            if index == 0:
                pitch = target
            else:
                if (bar % 4 == 1 or phrase % 3 == 1) and index <= len(motif) - 1:
                    degree_shift = motif[index] / 2.0
                    pitch = _fit_range(
                        _nearest_pitch_with_pc(
                            tones[index % len(tones)] if index % 2 else harmony.root_for_bar(bar),
                            current,
                        ),
                        low,
                        high,
                    )
                    if abs(degree_shift) > 0:
                        pitch += int(round(degree_shift))
                else:
                    step = rng.choice((-2, -1, -1, 0, 1, 1, 2, 3))
                    pitch = _nearest_scale_pitch(current + step, scale_pitches, low, high)
                if rng.random() < 0.35:
                    pitch = _nearest_pitch_with_pc(tones[index % len(tones)], pitch)
                pitch = _fit_range(int(clamp(pitch, low, high)), low, high)
            if pitch == current and index and rng.random() < 0.5:
                pitch = _nearest_scale_pitch(pitch + rng.choice((-2, 2, 3)), scale_pitches, low, high)
            velocity = 108 if start == 0 else (100 if start % 1 == 0 else 88)
            clip = min(float(duration), total - bar_position)
            if clip <= 0.02:
                continue
            notes.append(
                NoteEvent(
                    pitch=int(clamp(pitch, 24, 108)),
                    start_beat=round(bar_position + offset_beats, 6),
                    duration_beats=round(clip * 0.96, 6),
                    velocity=int(clamp(velocity, 1, 127)),
                )
            )
            current = pitch
    return TrackScore(name=name, role=role, layer=layer, gm_program=73, notes=notes, pan=0.0)


def _nearest_scale_pitch(pitch: int, scale_pitches: list[int], low: int, high: int) -> int:
    candidates = [candidate for candidate in scale_pitches if low <= candidate <= high]
    if not candidates:
        return int(clamp(pitch, low, high))
    return min(candidates, key=lambda candidate: (abs(candidate - pitch), candidate))


def _bass_line(
    brief: MusicalBrief,
    harmony: _Harmony,
    rng: random.Random,
    *,
    style: str,
    energy: str,
    layer: str,
) -> TrackScore:
    total = total_beats(brief)
    bpb = brief.beats_per_bar
    bars = int(brief.intro_bars + brief.loop_bars)
    low, high = (36, 60) if style in ("nes_8bit", "gb_8bit") else (28, 58)
    notes: list[NoteEvent] = []
    for bar in range(bars):
        bar_start = bar * bpb
        intro = bar < brief.intro_bars
        root = harmony.root_for_bar(bar)
        root_pitch = _fit_range(_nearest_pitch_with_pc(root, low + 5), low, high)
        tones = harmony.tones_for_bar(bar)
        fifth_pc = tones[2] if len(tones) > 2 else tones[-1]
        fifth_pitch = _fit_range(_nearest_pitch_with_pc(fifth_pc, root_pitch + 7), low, high)
        if intro:
            pattern = [(0.0, 2.0), (2.0, float(bpb - 2))]
        elif style in ("nes_8bit", "gb_8bit"):
            if energy == "frantic":
                pattern = [(index * 0.25, 0.22) for index in range(int(bpb * 4))]
            elif energy == "energetic":
                pattern = [(index * 0.5, 0.45) for index in range(int(bpb * 2))]
            else:
                pattern = [(index * 1.0, 0.9) for index in range(int(bpb))]
        elif style == "genesis_16bit":
            if energy in ("energetic", "frantic"):
                pattern = [
                    (0.0, 0.25), (0.5, 0.25), (1.0, 0.25), (1.5, 0.25),
                    (2.0, 0.25), (2.5, 0.25), (2.75, 0.2), (3.0, 0.25), (3.5, 0.25),
                ]
            else:
                pattern = [(0.0, 1.0), (1.0, 0.9), (2.0, 0.9), (3.0, 0.9)]
        else:
            if energy in ("energetic", "frantic"):
                pattern = [(0.0, 0.9), (1.0, 0.9), (2.0, 0.9), (3.0, 0.9)]
            else:
                pattern = [(0.0, 2.0), (2.0, 1.8)]
        for index, (start, duration) in enumerate(pattern):
            position = bar_start + start
            if position >= total - 1e-6:
                break
            if index == 0:
                pitch = root_pitch
            elif index % 4 == 2:
                pitch = fifth_pitch
            elif index % 2 == 1:
                pitch = root_pitch + 12 if root_pitch + 12 <= high else root_pitch
            else:
                pitch = root_pitch
            clip = min(float(duration), total - position)
            if clip <= 0.02:
                continue
            notes.append(
                NoteEvent(
                    pitch=int(clamp(pitch, 24, 108)),
                    start_beat=round(position, 6),
                    duration_beats=round(clip, 6),
                    velocity=100 if index == 0 else 92,
                )
            )
    return TrackScore(name="Bass", role="bass", layer=layer, gm_program=36, notes=notes, pan=0.0)


def _drum_pattern(brief: MusicalBrief, *, style: str, energy: str, layer: str) -> TrackScore:
    total = total_beats(brief)
    bpb = brief.beats_per_bar
    bars = int(brief.intro_bars + brief.loop_bars)
    notes: list[NoteEvent] = []
    kick = DRUM_MAP["kick"]
    snare = DRUM_MAP["snare"]
    hat = DRUM_MAP["hat"]
    open_hat = DRUM_MAP["hat_open"]
    crash = DRUM_MAP["crash"]
    for bar in range(bars):
        bar_start = bar * bpb
        intro = bar < brief.intro_bars
        if intro:
            continue  # intro estabelece sem bateria cheia (entra no loop)
        hits: list[tuple[float, int, int]] = []
        if energy == "calm":
            hits += [(0.0, kick, 100), (2.0, kick, 92), (1.0, snare, 78), (3.0, snare, 82)]
            hits += [(index * 1.0, hat, 70) for index in range(int(bpb))]
        elif energy == "medium":
            hits += [(0.0, kick, 108), (2.0, kick, 100), (2.5, kick, 88)]
            hits += [(1.0, snare, 100), (3.0, snare, 104)]
            hits += [(index * 0.5, hat, 74) for index in range(int(bpb * 2))]
        else:
            hits += [(0.0, kick, 112), (0.75, kick, 88), (2.0, kick, 108), (2.75, kick, 92)]
            hits += [(1.0, snare, 108), (3.0, snare, 112)]
            hits += [(index * 0.5, hat, 78) for index in range(int(bpb * 2))]
            hits += [(3.5, open_hat, 80)]
        if bar % 4 == 0:
            hits.append((0.0, crash, 84))
        for offset, pitch, velocity in hits:
            position = bar_start + offset
            if position >= total - 1e-6:
                continue
            notes.append(
                NoteEvent(
                    pitch=int(pitch),
                    start_beat=round(position, 6),
                    duration_beats=0.25,
                    velocity=int(velocity),
                )
            )
    return TrackScore(name="Drums", role="drums", layer=layer, gm_program=0, notes=notes, pan=0.0)


def _arp_track(brief: MusicalBrief, harmony: _Harmony, *, style: str, layer: str) -> TrackScore:
    """Harmonia de 8-bit: blocos de acorde que o validador expande em arpejos."""
    bpb = brief.beats_per_bar
    bars = int(brief.intro_bars + brief.loop_bars)
    chords: list[ChordBlock] = []
    for bar in range(bars):
        bar_start = bar * bpb
        tones = _voicing(brief, bar, harmony, 3, center=72)
        if len(tones) < 2:
            continue
        chords.append(
            ChordBlock(pitches=tones, start_beat=round(bar_start, 6), duration_beats=float(bpb))
        )
    track = TrackScore(
        name="Arpeggio",
        role="harmony_arp",
        layer=layer,
        gm_program=46,
        nes_duty=0.125,
        chords_for_arp=chords,
    )
    return track


def _sustain_track(
    brief: MusicalBrief,
    harmony: _Harmony,
    *,
    role: str,
    layer: str,
    name: str,
    gm_program: int,
    voices: int,
    center: int,
    pan: float,
    entry_from_bar: int = 0,
) -> TrackScore:
    bpb = brief.beats_per_bar
    bars = int(brief.intro_bars + brief.loop_bars)
    notes: list[NoteEvent] = []
    for bar in range(bars):
        if bar < entry_from_bar:
            continue
        bar_start = bar * bpb
        pitches = _voicing(brief, bar, harmony, voices, center)
        for voice_index, pitch in enumerate(pitches):
            notes.append(
                NoteEvent(
                    pitch=int(clamp(pitch, 24, 108)),
                    start_beat=round(bar_start, 6),
                    duration_beats=float(bpb) * 0.98,
                    velocity=76 - voice_index * 4,
                )
            )
    return TrackScore(
        name=name, role=role, layer=layer, gm_program=gm_program, notes=notes, pan=pan
    )


def _genesis_tracks(brief: MusicalBrief, harmony: _Harmony, rng: random.Random) -> list[TrackScore]:
    tracks = [
        _melody(brief, harmony, rng, octave=5, role="lead", layer="exploration", name="Lead FM"),
        _bass_line(brief, harmony, rng, style="genesis_16bit", energy=harmony.energy, layer="exploration"),
        _sustain_track(
            brief, harmony, role="pad", layer="exploration", name="Pad FM",
            gm_program=89, voices=1, center=60, pan=-0.15,
        ),
        _melody(
            brief, harmony, rng, octave=5, role="counter", layer="tension", name="Brass Counter",
            offset_beats=0.5, density_bias=0.7,
        ),
        _arp_track(brief, harmony, style="genesis_16bit", layer="exploration"),
        _drum_pattern(brief, style="genesis_16bit", energy=harmony.energy, layer="combat"),
    ]
    tracks[3].gm_program = 62
    tracks[4].name = "Bell Arp"
    tracks[4].gm_program = 14
    tracks[4].nes_duty = 0.125
    return tracks


def _layered_tracks(
    brief: MusicalBrief, harmony: _Harmony, rng: random.Random, style: str
) -> list[TrackScore]:
    orchestral = style == "orchestral_theme"
    tracks = [
        _melody(
            brief, harmony, rng, octave=5, role="lead", layer="exploration", name="Lead",
        ),
        _arp_track(brief, harmony, style=style, layer="exploration"),
        _bass_line(brief, harmony, rng, style=style, energy=harmony.energy, layer="exploration"),
        _sustain_track(
            brief, harmony, role="pad", layer="exploration", name="Pad",
            gm_program=52, voices=3 if orchestral else 2, center=60, pan=0.2,
        ),
    ]
    tracks[0].gm_program = 73 if not orchestral else 71
    tracks[1].name = "Harp Arp"
    tracks[1].gm_program = 46
    if orchestral:
        tracks.append(
            _sustain_track(
                brief, harmony, role="strings", layer="tension", name="Strings",
                gm_program=48, voices=2, center=67, pan=-0.35, entry_from_bar=brief.intro_bars,
            )
        )
        tracks.append(
            _melody(
                brief, harmony, rng, octave=4, role="counter", layer="tension", name="Horn Counter",
                offset_beats=1.0, density_bias=0.6,
            )
        )
        tracks[-1].gm_program = 60
        tracks.append(_drum_pattern(brief, style=style, energy=harmony.energy, layer="combat"))
        tracks.append(
            _sustain_track(
                brief, harmony, role="percussion", layer="combat", name="Timpani",
                gm_program=47, voices=1, center=48, pan=0.0, entry_from_bar=brief.intro_bars,
            )
        )
    else:
        tracks.append(
            _sustain_track(
                brief, harmony, role="strings", layer="tension", name="Strings",
                gm_program=48, voices=1, center=67, pan=-0.35, entry_from_bar=brief.intro_bars,
            )
        )
        tracks.append(
            _melody(
                brief, harmony, rng, octave=4, role="counter", layer="tension", name="Horn Counter",
                offset_beats=1.0, density_bias=0.6,
            )
        )
        tracks[-1].gm_program = 60
        tracks.append(_drum_pattern(brief, style=style, energy=harmony.energy, layer="combat"))
    return tracks


def _eight_bit_tracks(brief: MusicalBrief, harmony: _Harmony, rng: random.Random, style: str) -> list[TrackScore]:
    lead = _melody(brief, harmony, rng, octave=5, role="lead", layer="exploration", name="Lead")
    lead.nes_duty = 0.25
    lead.gm_program = 80
    lead.pan = -0.3 if style == "gb_8bit" else 0.0
    bass = _bass_line(brief, harmony, rng, style=style, energy=harmony.energy, layer="exploration")
    bass.pan = 0.0
    arp = _arp_track(brief, harmony, style=style, layer="exploration")
    arp.pan = 0.3 if style == "gb_8bit" else 0.0
    drums = _drum_pattern(brief, style=style, energy=harmony.energy, layer="exploration")
    drums.pan = 0.6 if style == "gb_8bit" else 0.0
    return [lead, arp, bass, drums]


def compose_offline(brief: MusicalBrief) -> CompositionBlueprint:
    """Compõe deterministicamente a partir de um brief; devolve o blueprint."""
    rng = random.Random(_seed(brief))
    harmony = _Harmony(brief=brief, bars=int(brief.intro_bars + brief.loop_bars), energy=MODE_ENERGY.get(brief.mode, "medium"))
    style = brief.style
    if style in ("nes_8bit", "gb_8bit"):
        tracks = _eight_bit_tracks(brief, harmony, rng, style)
    elif style == "genesis_16bit":
        tracks = _genesis_tracks(brief, harmony, rng)
    else:
        tracks = _layered_tracks(brief, harmony, rng, style)

    # Preenchimento do arpejo para estilos 6-bit: o sanitizador expande nas notas.
    blueprint = CompositionBlueprint(brief=brief, tracks=tracks)
    return blueprint


def compose_from_blueprint_hint(
    brief: MusicalBrief, fallback_factory: Any | None = None
) -> CompositionBlueprint:
    """Alias explícito usado pelo pipeline quando o LLM falha."""
    return (fallback_factory or compose_offline)(brief)
