"""Guardrails determinísticos (QA) de composição simbólica.

O LLM propõe; este módulo decide. Nada aqui chama a rede: são funções puras que
corrigem aritmética rítmica, notas fora do modo, polifonia impossível para o
chip, arpejos de 8-bit e metadados de loop. É a base do comando ``validate --fix``
e do ciclo de reparação antes de qualquer áudio ser renderizado.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from .schemas import (
    DRUM_MAP,
    LAYERS,
    LIMITS,
    MODES,
    NOTE_RANGES,
    ROLE_PRIORITY,
    ROLES,
    STYLE_PROFILE,
    CompositionBlueprint,
    NoteEvent,
    SchemaError,
    TrackScore,
    clamp,
    loop_start_beat,
    total_beats,
)

# ---------------------------------------------------------------------------
# Escalas e teoria
# ---------------------------------------------------------------------------

_ROMAN_DEGREES = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7}
_CHORD_RE = re.compile(r"^([#b]?)([ivIV]+)([°ø+o]?)(7|9|11|13|6|sus2|sus4|add9|maj7|m7)?$")

#: Resolução da grelha usada para medir/limitar polifonia (1/16 de batida).
VOICE_GRID = 1.0 / 16.0


def scale_pitch_classes(root_pc: int, mode: str) -> set[int]:
    """Classes de altura (0..11) permitidas no modo."""
    intervals = MODES.get(mode if mode in MODES else "major")
    return {(root_pc + interval) % 12 for interval in intervals}


def snap_to_scale(midi_pitch: int, root_pc: int, mode: str) -> int:
    """Aproxima uma nota para a escala modal (empate resolve para baixo)."""
    allowed = scale_pitch_classes(root_pc, mode)
    if midi_pitch % 12 in allowed:
        return int(midi_pitch)
    for delta in range(1, 7):
        low = midi_pitch - delta
        if low >= LIMITS["pitch"][0] and low % 12 in allowed:
            return int(low)
        high = midi_pitch + delta
        if high <= LIMITS["pitch"][1] and high % 12 in allowed:
            return int(high)
    return int(midi_pitch)


def scale_notes(root_pc: int, mode: str, octave: int = 4) -> list[int]:
    """Notas MIDI da escala numa oitava (octave=4 -> C4=60 no início)."""
    base = 12 * (octave + 1) + root_pc
    intervals = MODES.get(mode, MODES["major"])
    return [base + interval for interval in intervals]


def degree_to_pitch(root_pc: int, mode: str, degree: int, octave: int = 4) -> int:
    """Pitch MIDI de um grau (1..7) do modo, com oitavas relativas."""
    intervals = MODES.get(mode, MODES["major"])
    idx = (degree - 1) % 7
    octave_shift = (degree - 1) // 7
    base = 12 * (octave + 1) + root_pc
    return base + intervals[idx] + 12 * octave_shift


def parse_chord_symbol(symbol: str) -> dict[str, Any] | None:
    """Interpreta cifra romana (``i``, ``bVII``, ``V7``, ``iv°``...)."""
    match = _CHORD_RE.match((symbol or "").strip())
    if not match:
        return None
    accidental, roman, quality, extension = match.groups()
    degree = _ROMAN_DEGREES.get(roman.upper())
    if degree is None:
        return None
    return {
        "degree": degree,
        "accidental": 1 if accidental == "#" else (-1 if accidental == "b" else 0),
        "quality": "minor" if roman.islower() else "major",
        "diminished": quality in ("°", "o"),
        "augmented": quality == "+",
        "extension": extension or "",
    }


def chord_root_pc(symbol: str, root_pc: int, mode: str) -> int | None:
    parsed = parse_chord_symbol(symbol)
    if parsed is None:
        return None
    intervals = MODES.get(mode, MODES["major"])
    semitone = intervals[(parsed["degree"] - 1) % 7] + parsed["accidental"]
    return (root_pc + semitone) % 12


def chord_tone_pcs(symbol: str, root_pc: int, mode: str) -> set[int]:
    """Classes de altura da tríade (maior/menor/dim/aum) da cifra."""
    root = chord_root_pc(symbol, root_pc, mode)
    if root is None:
        return set()
    parsed = parse_chord_symbol(symbol) or {}
    if parsed.get("diminished"):
        return {root, (root + 3) % 12, (root + 6) % 12}
    if parsed.get("augmented"):
        return {root, (root + 4) % 12, (root + 8) % 12}
    third = 3 if parsed.get("quality") == "minor" else 4
    return {root, (root + third) % 12, (root + 7) % 12}


# ---------------------------------------------------------------------------
# Correções determinísticas
# ---------------------------------------------------------------------------


def enforce_monophonic(events: Iterable[NoteEvent], min_duration: float = 0.0625) -> list[NoteEvent]:
    """Impede sobreposição de notas em canais monofônicos (2A03, DMG, YM2612).

    Em colisão de onset simultâneo mantém a nota mais aguda (convenção do guia);
    em sobreposição parcial encurta a nota anterior até o novo onset.
    """
    ordered = sorted(events, key=lambda e: (round(e.start_beat, 6), -e.pitch, -e.velocity))
    cleaned: list[NoteEvent] = []
    for event in ordered:
        current = NoteEvent(
            pitch=int(event.pitch),
            start_beat=round(float(event.start_beat), 6),
            duration_beats=round(float(event.duration_beats), 6),
            velocity=int(event.velocity),
        )
        if cleaned and abs(current.start_beat - cleaned[-1].start_beat) < 1e-6:
            continue  # colisão exata: mantém apenas a primeira (mais aguda)
        while cleaned:
            previous = cleaned[-1]
            overlap = previous.end_beat() - current.start_beat
            if overlap <= 1e-6:
                break
            new_duration = round(current.start_beat - previous.start_beat, 6)
            if new_duration >= min_duration:
                previous.duration_beats = new_duration
                break
            cleaned.pop()  # anterior demasiado curta para existir: descartada
        cleaned.append(current)
    return cleaned


def expand_chiptune_arpeggio(
    chord_pitches: Iterable[int],
    start_beat: float,
    duration_beats: float,
    step_beats: float = 0.125,
    velocity: int = 80,
    max_notes: int = 512,
) -> list[NoteEvent]:
    """Converte tríades/tétrades em arpejos rápidos monofônicos (assinatura 8-bit)."""
    pitches = sorted({int(p) for p in chord_pitches})
    if len(pitches) < 2 or duration_beats <= 0 or step_beats <= 0:
        return []
    out: list[NoteEvent] = []
    cursor = float(start_beat)
    end = float(start_beat) + float(duration_beats)
    index = 0
    while cursor < end - 1e-6 and len(out) < max_notes:
        duration = min(step_beats, end - cursor)
        if duration <= 0.01:
            break
        out.append(
            NoteEvent(
                pitch=pitches[index % len(pitches)],
                start_beat=round(cursor, 6),
                duration_beats=round(duration, 6),
                velocity=velocity,
            )
        )
        cursor += step_beats
        index += 1
    return out


def _nearest_drum(pitch: int) -> int:
    valid = sorted(set(DRUM_MAP.values()))
    return min(valid, key=lambda candidate: (abs(candidate - pitch), candidate))


def _role_range(style: str, role: str) -> tuple[int, int]:
    low, high = NOTE_RANGES.get(role, (24, 108))
    if style in ("nes_8bit", "gb_8bit"):
        if role == "bass":
            low, high = 36, 60  # triangle/2A03 soa uma oitava abaixo do registo
        elif role == "lead":
            low, high = 45, 96
        elif role == "harmony_arp":
            low, high = 43, 96
    if style == "genesis_16bit" and role == "bass":
        low, high = 28, 58
    if style == "snes_16bit" and role == "bass":
        low, high = 28, 60
    return int(low), int(high)


def _assign_8bit_roles(tracks: list[TrackScore], style: str) -> tuple[list[TrackScore], list[dict[str, str]]]:
    """Garante um papel único por canal do chip (4 canais no NES/GB)."""
    profile = STYLE_PROFILE[style]
    available = list(profile["roles"])
    fixes: list[dict[str, str]] = []
    kept: list[TrackScore] = []
    seen: set[str] = set()
    # Ordena por prioridade para que o lead/bateria sobrevivam ao corte.
    ordered = sorted(
        tracks,
        key=lambda t: (-ROLE_PRIORITY.get(t.role, 50), -len(t.notes), t.name),
    )
    for track in ordered:
        role = track.role if track.role in available else "lead"
        if role in seen:
            replacement = next((r for r in available if r not in seen), None)
            if replacement is None:
                fixes.append(
                    {
                        "path": "tracks",
                        "message": f"pista {track.name!r} descartada: canais do chip esgotados",
                    }
                )
                continue
            fixes.append(
                {
                    "path": f"tracks/{track.name}/role",
                    "message": f"papel {role!r} duplicado; reatribuído para {replacement!r}",
                }
            )
            role = replacement
        track.role = role
        seen.add(role)
        kept.append(track)
    # Reordena por papel conforme o mapa de canais para previsibilidade.
    order = {role: index for index, role in enumerate(available)}
    kept.sort(key=lambda t: order.get(t.role, 99))
    return kept, fixes


def _trim_tracks(tracks: list[TrackScore], max_tracks: int) -> tuple[list[TrackScore], list[dict[str, str]]]:
    fixes: list[dict[str, str]] = []
    if len(tracks) <= max_tracks:
        return tracks, fixes
    ranked = sorted(tracks, key=lambda t: (-ROLE_PRIORITY.get(t.role, 50), -len(t.notes), t.name))
    kept = ranked[:max_tracks]
    for dropped in ranked[max_tracks:]:
        fixes.append(
            {
                "path": "tracks",
                "message": f"pista {dropped.name!r} removida: limite de {max_tracks} pistas do chip",
            }
        )
    order = {role: index for index, role in enumerate(ROLE_PRIORITY)}
    kept.sort(key=lambda t: (-ROLE_PRIORITY.get(t.role, 0), order.get(t.role, 99)))
    return kept, fixes


def _max_polyphony(comp: CompositionBlueprint) -> tuple[int, float]:
    """Máximo de notas simultâneas e o instante onde ocorre."""
    events: list[tuple[float, int]] = []
    for track in comp.tracks:
        for note in track.notes:
            events.append((note.start_beat, 1))
            events.append((note.end_beat(), -1))
    events.sort(key=lambda item: (item[0], item[1]))  # -1 antes de +1 no mesmo instante
    active = 0
    peak = 0
    peak_time = 0.0
    for time, delta in events:
        active += delta
        if active > peak:
            peak = active
            peak_time = time
    return peak, peak_time


def apply_voice_budget(
    comp: CompositionBlueprint, budget: int
) -> tuple[CompositionBlueprint, list[dict[str, str]]]:
    """Corta notas de menor prioridade quando a polifonia excede as vozes do chip."""
    fixes: list[dict[str, str]] = []
    peak, peak_time = _max_polyphony(comp)
    if peak <= budget:
        return comp, fixes

    entries: list[tuple[float, int, int, int]] = []
    for track_index, track in enumerate(comp.tracks):
        for note_index, note in enumerate(track.notes):
            entries.append((note.start_beat, 1, track_index, note_index))
            entries.append((note.end_beat(), 0, track_index, note_index))
    entries.sort(key=lambda item: (item[0], item[1]))

    active: dict[tuple[int, int], dict[str, Any]] = {}
    dropped: set[tuple[int, int]] = set()
    for time, kind, track_index, note_index in entries:
        key = (track_index, note_index)
        if kind == 0:
            active.pop(key, None)
            continue
        note = comp.tracks[track_index].notes[note_index]
        if key in dropped:
            continue
        active[key] = {
            "priority": ROLE_PRIORITY.get(comp.tracks[track_index].role, 50),
            "velocity": note.velocity,
            "pitch": note.pitch,
            "start": note.start_beat,
        }
        while len(active) > budget:
            victim_key, victim_meta = min(
                active.items(),
                key=lambda item: (
                    item[1]["priority"],
                    item[1]["velocity"],
                    item[1]["pitch"],
                ),
            )
            victim_track, victim_note = victim_key
            victim = comp.tracks[victim_track].notes[victim_note]
            if victim_meta["start"] >= time - 1e-9:
                dropped.add(victim_key)
                fixes.append(
                    {
                        "path": f"tracks/{comp.tracks[victim_track].name}/notes",
                        "message": (
                            f"nota {victim.pitch} em {victim.start_beat:.3f} removida "
                            f"(polifonia > {budget} vozes no chip)"
                        ),
                    }
                )
            else:
                new_duration = round(time - victim.start_beat, 6)
                if new_duration >= 0.0625:
                    victim.duration_beats = new_duration
                    fixes.append(
                        {
                            "path": f"tracks/{comp.tracks[victim_track].name}/notes",
                            "message": (
                                f"nota {victim.pitch} encurtada até {time:.3f} "
                                f"(polifonia > {budget} vozes)"
                            ),
                        }
                    )
                else:
                    dropped.add(victim_key)
                    fixes.append(
                        {
                            "path": f"tracks/{comp.tracks[victim_track].name}/notes",
                            "message": f"nota {victim.pitch} removida (polifonia > {budget} vozes)",
                        }
                    )
            active.pop(victim_key, None)

    for track_index, track in enumerate(comp.tracks):
        track.notes = [
            note for index, note in enumerate(track.notes) if (track_index, index) not in dropped
        ]
    return comp, fixes


def sanitize_composition(comp: CompositionBlueprint) -> tuple[CompositionBlueprint, list[dict[str, str]]]:
    """Aplica todas as correções determinísticas; devolve (blueprint, correções)."""
    snapshot = CompositionBlueprint.from_dict(comp.to_dict())
    brief = snapshot.brief
    style = brief.style
    profile = STYLE_PROFILE[style]
    fixes: list[dict[str, str]] = []
    total = total_beats(brief)
    loop_start = loop_start_beat(brief)

    # 1) Expansão de arpejos (idempotente: limpa os acordes depois de expandir).
    for track in snapshot.tracks:
        if not track.chords_for_arp:
            continue
        generated: list[NoteEvent] = []
        for chord in track.chords_for_arp:
            start = max(0.0, float(chord.start_beat))
            duration = min(float(chord.duration_beats), max(0.0, total - start))
            generated.extend(
                expand_chiptune_arpeggio(
                    chord.pitches,
                    start,
                    duration,
                    velocity=min(100, max(60, int(sum(n.velocity for n in track.notes) / max(1, len(track.notes))))),
                )
            )
        if generated:
            track.notes.extend(generated)
            fixes.append(
                {
                    "path": f"tracks/{track.name}/chords_for_arp",
                    "message": f"{len(generated)} notas de arpejo geradas a partir dos acordes",
                }
            )
        track.chords_for_arp = []

    # 2) Limite de pistas e papéis/canais.
    tracks, trim_fixes = _trim_tracks(snapshot.tracks, profile["max_tracks"])
    fixes.extend(trim_fixes)
    if style in ("nes_8bit", "gb_8bit"):
        tracks, role_fixes = _assign_8bit_roles(tracks, style)
        fixes.extend(role_fixes)
    snapshot.tracks = tracks

    # 3) Normalização nota a nota.
    valid_tracks: list[TrackScore] = []
    for track in snapshot.tracks:
        kept: list[NoteEvent] = []
        low, high = _role_range(style, track.role)
        for note in track.notes:
            if note.start_beat >= total - 1e-6:
                continue
            duration = min(note.duration_beats, total - note.start_beat)
            if duration <= 0.02:
                continue
            if track.role == "drums":
                if note.pitch not in DRUM_MAP.values():
                    note.pitch = _nearest_drum(note.pitch)
            else:
                snapped = snap_to_scale(note.pitch, brief.root_midi_pc, brief.mode)
                if snapped != note.pitch:
                    note.pitch = snapped
                if note.pitch < low or note.pitch > high:
                    note.pitch = int(clamp(note.pitch, low, high))
            note.start_beat = round(max(0.0, note.start_beat), 6)
            note.duration_beats = round(duration, 6)
            note.velocity = int(clamp(note.velocity, 1, 127))
            kept.append(note)
        if profile["monophonic"] and track.role != "drums":
            before = len(kept)
            kept = enforce_monophonic(kept)
            if len(kept) != before:
                fixes.append(
                    {
                        "path": f"tracks/{track.name}",
                        "message": f"{before - len(kept)} notas sobrepostas resolvidas (monofonia)",
                    }
                )
        elif track.role == "drums" and profile["monophonic"]:
            kept = enforce_monophonic(kept, min_duration=0.03125)
        if profile["hard_pan"]:
            pans = (-1.0, 1.0, 0.0, -1.0)
            track.pan = pans[min(len(valid_tracks), len(pans) - 1)]
        if kept:
            track.notes = kept
            valid_tracks.append(track)
    snapshot.tracks = valid_tracks

    if not snapshot.tracks:
        raise SchemaError("composição vazia após sanitização", [{"path": "tracks", "message": "sem notas"}])

    # 4) Orçamento de vozes do chip.
    snapshot, voice_fixes = apply_voice_budget(snapshot, int(profile["max_voices"]))
    fixes.extend(voice_fixes)
    snapshot.tracks = [track for track in snapshot.tracks if track.notes]
    if not snapshot.tracks:
        raise SchemaError("composição vazia após orçamento de vozes")

    # 5) Camadas coerentes com o brief.
    allowed_layers = set(brief.adaptive_layers) or set(LAYERS)
    for track in snapshot.tracks:
        if profile["layer_mode"] == "single":
            track.layer = "exploration"
        elif track.layer not in allowed_layers:
            track.layer = "exploration"

    # 6) Loop não vazio: intro precisa de pelo menos uma pista começando no loop.
    if brief.loop_type == "loop" and brief.intro_bars > 0:
        if not any(note.start_beat < loop_start + 1e-6 and note.end_beat() > loop_start for track in snapshot.tracks for note in track.notes):
            fixes.append(
                {
                    "path": "brief",
                    "message": "nenhuma nota atravessa o início do loop; a transição pode soar vazia",
                }
            )

    return snapshot, fixes


# ---------------------------------------------------------------------------
# Validação
# ---------------------------------------------------------------------------


@dataclass
class Issue:
    severity: str  # "error" | "warn" | "info"
    code: str
    message: str
    path: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
            "path": self.path,
        }


def validate_composition(comp: CompositionBlueprint) -> list[Issue]:
    """Auditoria determinística completa de um blueprint."""
    issues: list[Issue] = []
    brief = comp.brief
    style = brief.style
    profile = STYLE_PROFILE[style]
    total = total_beats(brief)

    if not comp.tracks:
        issues.append(Issue("error", "no_tracks", "blueprint sem pistas", "tracks"))

    # Contagem e papéis
    if len(comp.tracks) > profile["max_tracks"]:
        issues.append(
            Issue(
                "error",
                "too_many_tracks",
                f"{len(comp.tracks)} pistas > {profile['max_tracks']} canais de {profile['label']}",
                "tracks",
            )
        )
    seen_roles: dict[str, int] = {}
    for track in comp.tracks:
        seen_roles[track.role] = seen_roles.get(track.role, 0) + 1
        if not track.notes and not track.chords_for_arp:
            issues.append(Issue("warn", "empty_track", f"pista {track.name!r} sem notas", f"tracks/{track.name}"))
        elif not track.notes and track.chords_for_arp:
            issues.append(
                Issue(
                    "info",
                    "arp_pending",
                    f"pista {track.name!r} tem {len(track.chords_for_arp)} acordes que serão expandidos em arpejos",
                    f"tracks/{track.name}",
                )
            )
        if track.role not in ROLES:
            issues.append(Issue("error", "bad_role", f"papel inválido {track.role!r}", f"tracks/{track.name}"))
        if track.layer not in LAYERS:
            issues.append(Issue("warn", "bad_layer", f"camada inválida {track.layer!r}", f"tracks/{track.name}"))
        if profile["hard_pan"] and track.pan not in (-1.0, 0.0, 1.0):
            issues.append(
                Issue(
                    "warn",
                    "soft_pan_on_gb",
                    f"{track.name!r}: Game Boy usa panning rígido (-1/0/1)",
                    f"tracks/{track.name}/pan",
                )
            )
        if brief.style in ("nes_8bit", "gb_8bit") and track.nes_duty not in profile["duties"]:
            issues.append(
                Issue(
                    "warn",
                    "bad_duty",
                    f"{track.name!r}: duty {track.nes_duty} não existe no {profile['chip']}",
                    f"tracks/{track.name}/nes_duty",
                )
            )
    for role, count in seen_roles.items():
        if count > 1 and style in ("nes_8bit", "gb_8bit"):
            issues.append(
                Issue(
                    "error",
                    "duplicate_channel",
                    f"papel {role!r} repetido em {count} pistas: só há um canal por papel no {profile['chip']}",
                    "tracks",
                )
            )

    if style in ("snes_16bit", "orchestral_theme") and seen_roles.get("lead", 0) == 0:
        issues.append(Issue("warn", "no_lead", "nenhuma pista 'lead' definida", "tracks"))
    if style in ("nes_8bit", "gb_8bit"):
        for required in ("lead", "bass"):
            if seen_roles.get(required, 0) != 1:
                issues.append(
                    Issue("error", "missing_channel", f"falta o canal obrigatório {required!r}", "tracks")
                )

    # Notas: escala, registo, sobreposição, loop
    scale_pcs = scale_pitch_classes(brief.root_midi_pc, brief.mode)
    out_of_scale = 0
    out_of_range = 0
    invalid_drums = 0
    overlaps = 0
    same_pitch_overlaps = 0
    beyond_loop = 0
    for track in comp.tracks:
        low, high = _role_range(style, track.role)
        ordered = sorted(track.notes, key=lambda n: (n.start_beat, n.pitch))
        for index, note in enumerate(ordered):
            if track.role != "drums" and note.pitch % 12 not in scale_pcs:
                out_of_scale += 1
            if note.pitch < low or note.pitch > high:
                out_of_range += 1
            if track.role == "drums" and note.pitch not in DRUM_MAP.values():
                invalid_drums += 1
            if note.start_beat + note.duration_beats > total + 1e-6:
                beyond_loop += 1
            if index:
                previous = ordered[index - 1]
                if previous.pitch == note.pitch and previous.end_beat() > note.start_beat + 1e-6:
                    # Retrigger da mesma nota enquanto ela ainda soa: problema em qualquer estilo.
                    same_pitch_overlaps += 1
                if profile["monophonic"]:
                    if previous.end_beat() > note.start_beat + 1e-6 and previous.start_beat < note.start_beat - 1e-6:
                        overlaps += 1
                    elif abs(previous.start_beat - note.start_beat) < 1e-6:
                        overlaps += 1
        if ordered:
            first = ordered[0]
            last = max(ordered, key=lambda n: n.end_beat())
            if track.role in ("lead", "harmony_arp") and brief.loop_type == "loop":
                if brief.intro_bars == 0 and first.start_beat > 0.5:
                    issues.append(
                        Issue(
                            "warn",
                            "loop_starts_with_silence",
                            f"{track.name!r}: loop começa em silêncio ({first.start_beat:.2f} batidas)",
                            f"tracks/{track.name}",
                        )
                    )
                if last.end_beat() < total - 0.5:
                    issues.append(
                        Issue(
                            "warn",
                            "loop_ends_early",
                            f"{track.name!r}: termina {total - last.end_beat():.2f} batidas antes do fim do loop",
                            f"tracks/{track.name}",
                        )
                    )
        # Vazio por compasso (apenas lead)
        if track.role == "lead" and track.notes:
            for bar in range(brief.intro_bars + brief.loop_bars):
                bar_start = bar * brief.beats_per_bar
                bar_end = bar_start + brief.beats_per_bar
                if not any(n.start_beat < bar_end and n.end_beat() > bar_start for n in track.notes):
                    issues.append(
                        Issue(
                            "warn",
                            "empty_bar",
                            f"lead sem notas no compasso {bar + 1}",
                            f"tracks/{track.name}",
                        )
                    )
    if out_of_scale:
        issues.append(
            Issue(
                "error",
                "out_of_scale",
                f"{out_of_scale} notas fora de {brief.mode} (root pc {brief.root_midi_pc})",
                "tracks",
            )
        )
    if out_of_range:
        issues.append(Issue("warn", "out_of_range", f"{out_of_range} notas fora do registo do papel", "tracks"))
    if invalid_drums:
        issues.append(
            Issue("warn", "invalid_drums", f"{invalid_drums} notas de bateria fora do mapa GM 35-59", "tracks")
        )
    if overlaps:
        issues.append(
            Issue(
                "error",
                "overlap",
                f"{overlaps} sobreposições de notas num canal monofônico",
                "tracks",
            )
        )
    if same_pitch_overlaps:
        issues.append(
            Issue(
                "warn",
                "same_pitch_overlap",
                f"{same_pitch_overlaps} notas repetidas antes do fim da nota anterior (vai soar 'atropelado')",
                "tracks",
            )
        )
    if beyond_loop:
        issues.append(
            Issue("error", "beyond_loop", f"{beyond_loop} notas ultrapassam o fim do loop", "tracks")
        )

    # Polifonia do chip
    peak, peak_time = _max_polyphony(comp)
    if peak > profile["max_voices"]:
        issues.append(
            Issue(
                "error",
                "polyphony",
                f"pico de {peak} vozes simultâneas > {profile['max_voices']} do {profile['chip']} "
                f"(em {peak_time:.2f} batidas)",
                "tracks",
            )
        )

    # Cifras
    for symbol in brief.chord_progression:
        if parse_chord_symbol(symbol) is None:
            issues.append(
                Issue("warn", "bad_chord", f"cifra não reconhecida: {symbol!r}", "brief/chord_progression")
            )

    # Densidade (só melódicas: bateria não conta para "poluição" melódica)
    note_count = comp.notes_by_beat()
    arp_blocks = sum(len(track.chords_for_arp) for track in comp.tracks)
    # A densidade que importa musicalmente é a das linhas melódicas (lead e
    # contramelodia). Arpejos de 32 avos, baixo motor e bateria são densos por
    # natureza nesses estilos e não contam como "poluição".
    melodic_notes = sum(
        len(track.notes)
        for track in comp.tracks
        if track.role in ("lead", "counter")
    )
    if note_count == 0 and arp_blocks == 0:
        issues.append(Issue("error", "no_notes", "composição sem notas", "tracks"))
    elif note_count < 8:
        issues.append(Issue("warn", "too_sparse", f"apenas {note_count} notas", "tracks"))
    total_duration = total * 60.0 / brief.bpm
    density = melodic_notes / max(total_duration, 0.1)
    if density > 12:
        issues.append(
            Issue(
                "warn",
                "too_dense",
                f"densidade melódica {density:.1f} notas/s (pode soar a ruído/atropelo)",
                "tracks",
            )
        )

    # Intro/loop
    if brief.loop_type == "loop" and brief.intro_bars == 0 and brief.loop_bars < 4:
        issues.append(Issue("warn", "short_loop", "loop muito curto para música de fundo", "brief"))

    return issues


def score_issues(issues: Iterable[Issue]) -> dict[str, Any]:
    errors = [item for item in issues if item.severity == "error"]
    warnings = [item for item in issues if item.severity == "warn"]
    infos = [item for item in issues if item.severity == "info"]
    score = max(0, min(100, 100 - 15 * len(errors) - 3 * len(warnings)))
    grade = "A" if score >= 90 else "B" if score >= 75 else "C" if score >= 60 else "D" if score >= 40 else "F"
    return {
        "score": score,
        "grade": grade,
        "errors": len(errors),
        "warnings": len(warnings),
        "infos": len(infos),
        "ok": not errors,
    }


def music_stats(comp: CompositionBlueprint) -> dict[str, Any]:
    """Métricas objetivas usadas no relatório e pelo crítico offline."""
    brief = comp.brief
    total = total_beats(brief)
    peak, peak_time = _max_polyphony(comp)
    per_track: list[dict[str, Any]] = []
    for track in comp.tracks:
        starts = [note.start_beat for note in track.notes]
        per_track.append(
            {
                "name": track.name,
                "role": track.role,
                "layer": track.layer,
                "notes": len(track.notes),
                "first_beat": round(min(starts), 3) if starts else None,
                "last_beat": round(max(n.end_beat() for n in track.notes), 3) if track.notes else None,
            }
        )
    duration_seconds = round(total * 60.0 / brief.bpm, 3)
    return {
        "title": brief.title,
        "style": brief.style,
        "bpm": brief.bpm,
        "duration_seconds": duration_seconds,
        "total_beats": total,
        "loop_start_beat": loop_start_beat(brief),
        "tracks": per_track,
        "notes": comp.notes_by_beat(),
        "peak_polyphony": peak,
        "peak_polyphony_at": round(peak_time, 3),
        "density_notes_per_second": round(comp.notes_by_beat() / max(duration_seconds, 0.1), 2),
        "scale": f"{brief.mode} / root pc {brief.root_midi_pc}",
    }


def repair_plan(issues: Iterable[Issue]) -> list[str]:
    """Traduz problemas em instruções curtas para o agente compositor."""
    suggestions: list[str] = []
    for issue in issues:
        if issue.severity != "error":
            continue
        if issue.code == "too_many_tracks":
            suggestions.append(
                "Reduza o número de pistas: NES/GB têm 4 canais, Genesis tem 6 FM + DAC, SNES tem 8 vozes."
            )
        elif issue.code == "duplicate_channel":
            suggestions.append("Não repita papéis: cada canal do chip precisa de um papel distinto.")
        elif issue.code == "out_of_scale":
            suggestions.append("Use apenas notas da escala declarada no brief (sem cromatismos fora do modo).")
        elif issue.code == "overlap":
            suggestions.append("Em canais monofônicos, nunca sobreponha notas: encurte antes do próximo onset.")
        elif issue.code == "beyond_loop":
            suggestions.append("Todas as notas devem caber em (intro_bars + loop_bars) × beats_per_bar.")
        elif issue.code == "polyphony":
            suggestions.append("Respeite o limite de vozes simultâneas do chip.")
        elif issue.code == "missing_channel":
            suggestions.append("Inclua as pistas obrigatórias lead e bass.")
        elif issue.code == "no_notes":
            suggestions.append("Preencha as notas: o blueprint chegou vazio.")
        else:
            suggestions.append(f"Corrija: {issue.message}")
    # dedup preservando ordem
    seen: set[str] = set()
    unique: list[str] = []
    for item in suggestions:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique
