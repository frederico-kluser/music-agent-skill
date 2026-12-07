"""Compositor determinístico offline (sem LLM).

É a espinha dorsal de três coisas: (a) ``--offline`` / CI sem chave; (b) o
*failsafe* quando o LLM devolve um blueprint inválido depois das reparações; e
(c) o exemplo didático de como preencher o contrato.

A música é gerada com teoria musical clássica e respeita a métrica declarada:

* o motivo (``leitmotif_intervals``) é aplicado em **semitons reais** sobre uma
  âncora de frase, não dividido por dois;
* fundamental, terça e quinta vêm da função da cifra (não da ordenação de PCs);
* cada compasso usa a grade do seu numerador/denominador (3/4, 4/4, 5/4, 6/8,
  7/8) sem vazar ataques para o compasso seguinte;
* a percussão monofônica preserva bumbo/caixa antes de chimbais;
* os papéis são limitados aos canais físicos do estilo (nunca ``strings`` num
  NES, nunca 6 FM + DAC no Genesis).
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Any

from .qa import (
    chord_root_pc,
    chord_supported,
    chord_tone_pcs,
    snap_pitch_into_range,
)
from .schemas import (
    DRUM_MAP,
    LAYERS,
    MODE_PROGRESSIONS,
    NOTE_RANGES,
    ChordBlock,
    CompositionBlueprint,
    MusicalBrief,
    NoteEvent,
    SchemaError,
    TrackScore,
    clamp,
    is_layered,
    quarter_beats_per_bar,
    total_beats,
)

#: Unidade rítmica mínima por energia (em semínimas).
_GRID: dict[str, float] = {
    "calm": 1.0,
    "medium": 0.5,
    "energetic": 0.5,
    "frantic": 0.25,
}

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
    material = (
        f"{brief.title}|{brief.style}|{brief.bpm}|{brief.mode}|{brief.root_midi_pc}|"
        f"{brief.beats_per_bar}/{brief.beat_unit}|{brief.loop_type}"
    ).lower()
    return int(hashlib.sha1(material.encode("utf-8")).hexdigest()[:12], 16)


def _safe_pc(pitch: int) -> int:
    return int(pitch) % 12


@dataclass
class _Harmony:
    brief: MusicalBrief
    qpb: float

    def symbol_for_bar(self, bar: int) -> str:
        progression = self.brief.chord_progression or list(MODE_PROGRESSIONS[self.brief.mode])
        if self.brief.intro_bars and bar < self.brief.intro_bars:
            return progression[0]
        loop_bar = max(0, bar - self.brief.intro_bars)
        return progression[loop_bar % len(progression)]

    def root_pc_for_bar(self, bar: int) -> int:
        root = chord_root_pc(self.symbol_for_bar(bar), self.brief.root_midi_pc, self.brief.mode)
        return int(root) if root is not None else int(self.brief.root_midi_pc)

    def tones_for_bar(self, bar: int) -> list[int]:
        tones = chord_tone_pcs(
            self.symbol_for_bar(bar), self.brief.root_midi_pc, self.brief.mode
        )
        return sorted(tones)

    def assert_supported(self) -> None:
        for symbol in self.brief.chord_progression:
            if not chord_supported(symbol, self.brief.mode):
                raise SchemaError(
                    f"progressão {self.brief.chord_progression!r} não é representável em {self.brief.mode}",
                    [{"path": "brief.chord_progression", "message": f"grau inválido: {symbol}"}],
                )


def _nearest_pc(pc: int, target: int, low: int, high: int) -> int:
    base = int(target) - (int(target) % 12) + (int(pc) % 12)
    candidates = [base - 12, base, base + 12]
    return int(clamp(min(candidates, key=lambda pitch: (abs(pitch - target), pitch)), low, high))


def _fit(pitch: int, low: int, high: int) -> int:
    while pitch < low:
        pitch += 12
    while pitch > high:
        pitch -= 12
    return int(pitch)


def _chord_voicing(brief: MusicalBrief, harmony: _Harmony, bar: int, count: int, center: int) -> list[int]:
    """Escolhe ``count`` classes do acorde próximas de ``center`` (sem repetir PC)."""
    pcs = harmony.tones_for_bar(bar)
    if not pcs:
        return []
    chosen: list[int] = []
    used: set[int] = set()
    for index, pc in enumerate(pcs):
        pitch = _nearest_pc(pc, center + (index % 2) * 12, 24, 108)
        if pitch % 12 in used:
            pitch += 12
        if pitch % 12 in used:
            continue
        used.add(pitch % 12)
        chosen.append(int(clamp(pitch, 24, 108)))
        if len(chosen) >= count:
            break
    return sorted(chosen)


# ---------------------------------------------------------------------------
# Ritmo
# ---------------------------------------------------------------------------


def rhythm_onsets(energy: str, qpb: float, rng: random.Random, variant: int = 0) -> list[tuple[float, float]]:
    """Gera ``(início, duração)`` dentro de um compasso de ``qpb`` semínimas.

    Os onsets ficam sempre em ``[0, qpb)`` e a soma das durações cobre o
    compasso; nenhuma nota transborda para o compasso seguinte.
    """
    if qpb <= 0:
        return [(0.0, 0.25)]
    energy = energy if energy in _GRID else "medium"
    unit = min(_GRID[energy], qpb)
    # grade de onsets alinhada à subdivisão, com o último onset sempre antes do fim
    divisions = max(1, int(round(qpb / unit)))
    onsets: list[float] = []
    if energy == "calm":
        onsets = [0.0]
        if qpb >= 3:
            onsets.append(2.0 if qpb >= 4 else 1.0)
        if qpb - 1.0 > onsets[-1] + 1e-9 and qpb - 1.0 < qpb - 1e-6:
            onsets.append(round(qpb - 1.0, 6))
    elif energy == "medium":
        onsets = [round(index * 1.0, 6) for index in range(int(qpb) + (1 if qpb % 1 else 0))]
    elif energy == "energetic":
        onsets = [round(index * 0.5, 6) for index in range(divisions)]
    else:  # frantic
        onsets = [round(index * 0.25, 6) for index in range(divisions)]
    onsets = [value for value in onsets if 0 <= value < qpb - 1e-9]
    if not onsets:
        onsets = [0.0]
    # variação determinística: remove/duplica um onset interno, mantendo o compasso
    if variant and len(onsets) > 2:
        if variant % 3 == 0:
            onsets.pop(rng.randrange(1, len(onsets)))
        elif variant % 3 == 1:
            candidate = onsets[rng.randrange(0, len(onsets))]
            shifted = candidate + 0.5
            if shifted < qpb - 1e-9 and shifted not in onsets:
                onsets.append(round(shifted, 6))
                onsets.sort()
        else:
            onsets = onsets[::2] or [0.0]
    if variant % 2 == 1 and qpb - 1.0 >= 0 and (qpb - 1.0) not in onsets and qpb >= 2:
        onsets.append(round(qpb - 1.0, 6))
        onsets = sorted(set(onsets))
    result: list[tuple[float, float]] = []
    for index, start in enumerate(onsets):
        end = onsets[index + 1] if index + 1 < len(onsets) else qpb
        duration = max(0.0625, round(end - start, 6))
        if start + duration > qpb + 1e-9:
            duration = max(0.0625, round(qpb - start, 6))
        result.append((start, duration))
    return result


# ---------------------------------------------------------------------------
# Melodia, baixo e percussão
# ---------------------------------------------------------------------------


def _phrase_anchor(brief: MusicalBrief, bar: int, harmony: _Harmony, low: int, high: int) -> int:
    root = harmony.root_pc_for_bar(bar)
    center = 12 * (5 + 1) + root
    center = int(clamp(center, low, high))
    return snap_pitch_into_range(center, brief.root_midi_pc, brief.mode, low, high)


def _melody(
    brief: MusicalBrief,
    harmony: _Harmony,
    rng: random.Random,
    *,
    role: str,
    layer: str,
    name: str,
    octave: int,
    gm_program: int,
    offset_beats: float = 0.0,
    density_bias: float = 1.0,
) -> TrackScore:
    """Melodia principal com motivo em semitons reais e acentos em tons do acorde."""
    total = total_beats(brief)
    qpb = harmony.qpb
    bars = int(brief.intro_bars + brief.loop_bars)
    low, high = NOTE_RANGES.get(role, (45, 96))
    if brief.style in ("nes_8bit", "gb_8bit") and role == "lead":
        low, high = 45, 96
    energy = MODE_ENERGY.get(brief.mode, "medium")
    motif = [int(value) for value in brief.leitmotif_intervals]
    notes: list[NoteEvent] = []
    current = _phrase_anchor(brief, 0, harmony, low, high)
    anchor = current
    for bar in range(bars):
        bar_start = bar * qpb
        intro = bar < brief.intro_bars
        variant = (bar // 2) + (1 if role == "counter" else 0)
        pattern = rhythm_onsets("calm" if intro else energy, qpb, rng, variant=variant)
        if density_bias < 0.9:
            pattern = pattern[: max(1, len(pattern) // 2)]
        tones = harmony.tones_for_bar(bar)
        root = harmony.root_pc_for_bar(bar)
        phrase_start = (bar % 4) == 0
        if phrase_start:
            anchor = _phrase_anchor(brief, bar, harmony, low, high)
            current = anchor
        for index, (start, duration) in enumerate(pattern):
            position = bar_start + start
            if position >= total - 1e-6:
                continue
            if phrase_start and index < len(motif):
                pitch = anchor + motif[index]
                pitch = snap_pitch_into_range(pitch, brief.root_midi_pc, brief.mode, low, high)
            elif index == 0:
                pitch = snap_pitch_into_range(
                    _nearest_pc(root, anchor, low, high), brief.root_midi_pc, brief.mode, low, high
                )
            else:
                # contorno por grau da escala, com acento em tom do acorde nos tempos fortes
                if start % 1.0 < 1e-9 and tones:
                    target_pc = tones[(index + bar) % len(tones)]
                    pitch = _nearest_pc(target_pc, current, low, high)
                else:
                    step = rng.choice((-2, -1, -1, 0, 1, 1, 2))
                    pitch = current + step
                pitch = snap_pitch_into_range(pitch, brief.root_midi_pc, brief.mode, low, high)
            duration = max(0.0625, min(float(duration), total - position))
            velocity = 108 if start == 0 and not intro else (100 if start % 1.0 < 1e-9 else 88)
            notes.append(
                NoteEvent(
                    pitch=int(pitch),
                    start_beat=round(position + offset_beats, 6),
                    duration_beats=round(duration, 6),
                    velocity=int(clamp(velocity, 1, 127)),
                )
            )
            current = int(pitch)
    return TrackScore(
        name=name,
        role=role,
        layer=layer,
        gm_program=gm_program,
        notes=notes,
        pan=0.0,
    )


def _bass_line(
    brief: MusicalBrief,
    harmony: _Harmony,
    rng: random.Random,
    *,
    style: str,
    layer: str,
) -> TrackScore:
    total = total_beats(brief)
    qpb = harmony.qpb
    bars = int(brief.intro_bars + brief.loop_bars)
    low, high = NOTE_RANGES["bass"]
    if style in ("nes_8bit", "gb_8bit"):
        low, high = 36, 60
    elif style == "genesis_16bit":
        low, high = 28, 58
    elif style == "snes_16bit":
        low, high = 28, 60
    energy = MODE_ENERGY.get(brief.mode, "medium")
    notes: list[NoteEvent] = []
    for bar in range(bars):
        bar_start = bar * qpb
        intro = bar < brief.intro_bars
        root_pc = harmony.root_pc_for_bar(bar)
        tones = harmony.tones_for_bar(bar) or [root_pc]
        root_pitch = _nearest_pc(root_pc, 43, low, high)
        fifth_pc = tones[2] if len(tones) > 2 else (root_pc + 7) % 12
        fifth_pitch = _nearest_pc(fifth_pc, root_pitch + 7, low, high)
        if intro:
            steps = [(0.0, qpb * 0.5), (qpb * 0.5, qpb * 0.5)]
        elif energy == "frantic":
            steps = [(index * 0.25, 0.25) for index in range(int(qpb / 0.25))]
        elif energy == "energetic":
            steps = [(index * 0.5, 0.5) for index in range(int(qpb / 0.5))]
        elif energy == "medium":
            steps = [(index * 1.0, 0.9) for index in range(int(qpb))]
        else:
            steps = [(0.0, qpb * 0.5), (qpb * 0.5, qpb * 0.5)]
        if not steps:
            steps = [(0.0, qpb)]
        for index, (start, duration) in enumerate(steps):
            position = bar_start + start
            if position >= total - 1e-6:
                break
            if index == 0:
                pitch = root_pitch
            elif index % 4 == 3:
                pitch = fifth_pitch
            elif index % 2 == 1 and style not in ("nes_8bit", "gb_8bit"):
                pitch = fifth_pitch
            else:
                pitch = root_pitch
            clip = min(duration, total - position)
            notes.append(
                NoteEvent(
                    pitch=int(pitch),
                    start_beat=round(position, 6),
                    duration_beats=round(clip, 6),
                    velocity=100 if index == 0 else 92,
                )
            )
    return TrackScore(name="Bass", role="bass", layer=layer, gm_program=36, notes=notes, pan=0.0)


def _drum_pattern(
    brief: MusicalBrief, *, style: str, layer: str, energy: str | None = None
) -> TrackScore:
    """Percussão monofônica: bumbo/caixa primeiro, chimbais onde sobra grade.

    Num console com um canal de ruído/DAC, dois hits simultâneos são
    impossíveis; priorizar o backbeat evita que o saneamento transforme a
    bateria em uma sequência de chimbais.
    """
    total = total_beats(brief)
    qpb = quarter_beats_per_bar(brief)
    bars = int(brief.intro_bars + brief.loop_bars)
    energy = energy or MODE_ENERGY.get(brief.mode, "medium")
    grid = 0.5 if qpb % 1.0 == 0 else 0.25
    grid = 0.25 if energy in ("energetic", "frantic") and grid == 0.5 else grid
    notes: list[NoteEvent] = []
    for bar in range(bars):
        bar_start = bar * qpb
        intro = bar < brief.intro_bars
        if intro:
            continue
        slots: list[float] = []
        value = 0.0
        while value < qpb - 1e-9:
            slots.append(round(value, 6))
            value += grid
        assignments: dict[float, tuple[int, int]] = {}
        # bumbo nos tempos fortes
        kick_slots = [0.0]
        if qpb >= 4:
            kick_slots.append(round(qpb / 2.0, 6))
        elif qpb >= 3:
            kick_slots.append(round(qpb / 2.0, 6))
        for slot in kick_slots:
            if slot in slots:
                assignments[slot] = (DRUM_MAP["kick"], 112)
        # caixa no contratempo (meio do compasso / dois terços)
        snare_slots = []
        if qpb >= 4:
            snare_slots = [1.0, 3.0] if qpb == 4 else [1.0, round(qpb - 1.0, 6)]
        elif qpb > 2:
            snare_slots = [round(qpb / 2.0, 6)] if qpb != 4 else [1.0, 3.0]
        for slot in snare_slots:
            slot = round(slot, 6)
            if slot in slots and slot not in assignments:
                assignments[slot] = (DRUM_MAP["snare"], 106)
        # chimbais nos restantes
        for slot in slots:
            if slot in assignments:
                continue
            assignments[slot] = (DRUM_MAP["hat"], 72 if slot % 1.0 else 82)
        # viradas marcadas no fim de frases
        if bar % 4 == 3 and slots:
            crash_slot = slots[0]
            assignments[crash_slot] = (DRUM_MAP["crash"], 84)
        for slot in sorted(assignments):
            pitch, velocity = assignments[slot]
            position = bar_start + slot
            if position >= total - 1e-6:
                continue
            notes.append(
                NoteEvent(
                    pitch=int(pitch),
                    start_beat=round(position, 6),
                    duration_beats=0.125,
                    velocity=int(velocity),
                )
            )
    return TrackScore(name="Drums", role="drums", layer=layer, gm_program=0, notes=notes, pan=0.0)


def _arp_track(
    brief: MusicalBrief, harmony: _Harmony, *, style: str, layer: str, gm_program: int, step: float
) -> TrackScore:
    qpb = harmony.qpb
    bars = int(brief.intro_bars + brief.loop_bars)
    chords: list[ChordBlock] = []
    for bar in range(bars):
        tones = _chord_voicing(brief, harmony, bar, 3, center=72)
        if len(tones) < 2:
            continue
        chords.append(
            ChordBlock(
                pitches=tones,
                start_beat=round(bar * qpb, 6),
                duration_beats=float(qpb),
            )
        )
    return TrackScore(
        name="Arpeggio",
        role="harmony_arp",
        layer=layer,
        gm_program=gm_program,
        nes_duty=0.125,
        chords_for_arp=chords,
        arp_step_beats=float(step),
    )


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
    qpb = harmony.qpb
    bars = int(brief.intro_bars + brief.loop_bars)
    notes: list[NoteEvent] = []
    for bar in range(bars):
        if bar < entry_from_bar:
            continue
        pitches = _chord_voicing(brief, harmony, bar, voices, center)
        for voice_index, pitch in enumerate(pitches):
            notes.append(
                NoteEvent(
                    pitch=int(clamp(pitch, 24, 108)),
                    start_beat=round(bar * qpb, 6),
                    duration_beats=round(float(qpb) * 0.98, 6),
                    velocity=int(76 - voice_index * 4),
                )
            )
    return TrackScore(name=name, role=role, layer=layer, gm_program=gm_program, notes=notes, pan=pan)


def _layer_for(role: str, brief: MusicalBrief, default: str) -> str:
    allowed = list(brief.adaptive_layers) if is_layered(brief.style) else ["exploration"]
    if not allowed:
        allowed = list(LAYERS)
    preferred = {
        "drums": "combat",
        "percussion": "combat",
        "counter": "tension",
        "strings": "tension",
        "pad": "exploration",
        "lead": "exploration",
        "harmony_arp": "exploration",
        "bass": "exploration",
    }.get(role, default)
    return preferred if preferred in allowed else allowed[0]


def _tracks_8bit(brief: MusicalBrief, harmony: _Harmony, rng: random.Random, style: str) -> list[TrackScore]:
    lead = _melody(
        brief, harmony, rng, role="lead", layer="exploration", name="Lead", octave=5,
        gm_program=80, density_bias=1.0,
    )
    lead.nes_duty = 0.25
    bass = _bass_line(brief, harmony, rng, style=style, layer="exploration")
    arp = _arp_track(
        brief, harmony, style=style, layer="exploration",
        gm_program=46, step=0.125,
    )
    drums = _drum_pattern(brief, style=style, layer="exploration")
    tracks = [lead, arp, bass, drums]
    if style == "gb_8bit":
        # panning rígido válido: melodia centro, arpejo esquerda, baixo centro, ruído direita
        for track, pan in zip(tracks, (0.0, -1.0, 0.0, 1.0)):
            track.pan = pan
    return tracks


def _tracks_genesis(brief: MusicalBrief, harmony: _Harmony, rng: random.Random) -> list[TrackScore]:
    lead = _melody(
        brief, harmony, rng, role="lead", layer=_layer_for("lead", brief, "exploration"),
        name="Lead FM", octave=5, gm_program=81,
    )
    bass = _bass_line(brief, harmony, rng, style="genesis_16bit", layer=_layer_for("bass", brief, "exploration"))
    pad = _sustain_track(
        brief, harmony, role="pad", layer=_layer_for("pad", brief, "exploration"), name="Pad FM",
        gm_program=89, voices=1, center=60, pan=-0.15,
    )
    counter = _melody(
        brief, harmony, rng, role="counter", layer=_layer_for("counter", brief, "tension"),
        name="Brass Counter", octave=4, gm_program=62, offset_beats=0.5, density_bias=0.7,
    )
    arp = _arp_track(
        brief, harmony, style="genesis_16bit", layer=_layer_for("harmony_arp", brief, "exploration"),
        gm_program=14, step=0.25,
    )
    drums = _drum_pattern(
        brief, style="genesis_16bit", layer=_layer_for("drums", brief, "combat"),
    )
    return [lead, bass, counter, pad, arp, drums]


def _tracks_layered(
    brief: MusicalBrief, harmony: _Harmony, rng: random.Random, style: str
) -> list[TrackScore]:
    orchestral = style == "orchestral_theme"
    lead = _melody(
        brief, harmony, rng, role="lead", layer=_layer_for("lead", brief, "exploration"),
        name="Lead", octave=5, gm_program=71 if orchestral else 73,
    )
    arp = _arp_track(
        brief, harmony, style=style, layer=_layer_for("harmony_arp", brief, "exploration"),
        gm_program=46, step=0.25 if orchestral else 0.125,
    )
    bass = _bass_line(brief, harmony, rng, style=style, layer=_layer_for("bass", brief, "exploration"))
    pad = _sustain_track(
        brief, harmony, role="pad", layer=_layer_for("pad", brief, "exploration"), name="Pad",
        gm_program=52, voices=3 if orchestral else 2, center=60, pan=0.2,
    )
    counter = _melody(
        brief, harmony, rng, role="counter", layer=_layer_for("counter", brief, "tension"),
        name="Counter", octave=4, gm_program=60, offset_beats=1.0, density_bias=0.6,
    )
    strings = _sustain_track(
        brief, harmony, role="strings", layer=_layer_for("strings", brief, "tension"), name="Strings",
        gm_program=48, voices=2 if orchestral else 1, center=67, pan=-0.35,
        entry_from_bar=brief.intro_bars,
    )
    drums = _drum_pattern(
        brief, style=style, layer=_layer_for("drums", brief, "combat"),
    )
    tracks = [lead, arp, bass, pad, counter, strings, drums]
    if orchestral:
        tracks.append(
            _sustain_track(
                brief, harmony, role="percussion", layer=_layer_for("percussion", brief, "combat"),
                name="Timpani", gm_program=47, voices=1, center=48, pan=0.0,
                entry_from_bar=brief.intro_bars,
            )
        )
    return tracks


def compose_offline(brief: MusicalBrief) -> CompositionBlueprint:
    """Compõe deterministicamente a partir de um brief; devolve o blueprint."""
    harmony = _Harmony(brief=brief, qpb=quarter_beats_per_bar(brief))
    harmony.assert_supported()
    rng = random.Random(_seed(brief))
    style = brief.style
    if style in ("nes_8bit", "gb_8bit"):
        tracks = _tracks_8bit(brief, harmony, rng, style)
    elif style == "genesis_16bit":
        tracks = _tracks_genesis(brief, harmony, rng)
    else:
        tracks = _tracks_layered(brief, harmony, rng, style)
    return CompositionBlueprint(brief=brief, tracks=tracks)


def compose_from_blueprint_hint(
    brief: MusicalBrief, fallback_factory: Any | None = None
) -> CompositionBlueprint:
    """Alias explícito usado pelo pipeline quando o LLM falha."""
    return (fallback_factory or compose_offline)(brief)


__all__ = [
    "MODE_ENERGY",
    "compose_from_blueprint_hint",
    "compose_offline",
    "rhythm_onsets",
]
