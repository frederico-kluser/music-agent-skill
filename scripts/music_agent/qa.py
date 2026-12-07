"""Guardrails determinísticos (QA) de composição simbólica.

O LLM propõe; este módulo decide. Nada aqui chama a rede: são funções puras que
corrigem aritmética rítmica, notas fora do modo, polifonia impossível para o
chip, arpejos de 8-bit e metadados de loop. É a base do comando ``validate --fix``
e do ciclo de reparação antes de qualquer áudio ser renderizado.

Regras estruturais que este módulo garante:

* cada papel tem um canal físico válido no estilo (nunca uma pista melódica é
  convertida em bateria sem substituição explícita);
* o 2A03 é mono (pan 0), o DMG usa pan rígido; decisões válidas são preservadas;
* a percussão monofônica preserva bumbo/caixa antes de chimbais;
* o encaixe modal e a tessitura são resolvidos **juntos** (interseção);
* a expansão de ``chords_for_arp`` consome os blocos, tornando o saneamento
  idempotente.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .schemas import (
    DRUM_FAMILY,
    DRUM_PRIORITY,
    LAYERS,
    LIMITS,
    NOTE_RANGES,
    ROLE_PRIORITY,
    ROLE_SUBSTITUTES,
    ROLES,
    STYLE_PROFILE,
    VALID_DRUM_NOTES,
    CompositionBlueprint,
    NoteEvent,
    SchemaError,
    TrackScore,
    chord_root_pc,
    chord_supported,
    chord_tone_pcs,
    clamp,
    loop_start_beat,
    mode_degree_count,
    mode_intervals,
    parse_chord_symbol,
    quarter_beats_per_bar,
    supports_degree,
    total_beats,
)

#: Resolução da grelha usada para medir/limitar polifonia (1/16 de batida).
VOICE_GRID = 1.0 / 16.0

#: Ordem de precedência quando duas notas disputam o mesmo canal monofônico.
PERCUSSION_FAMILY_PRIORITY = {1: 100, 2: 60, 3: 30, 4: 20}


# ---------------------------------------------------------------------------
# Escalas e teoria
# ---------------------------------------------------------------------------


def scale_pitch_classes(root_pc: int, mode: str) -> set[int]:
    """Classes de altura (0..11) permitidas no modo."""
    return {(int(root_pc) + interval) % 12 for interval in mode_intervals(mode)}


def snap_to_scale(midi_pitch: int, root_pc: int, mode: str) -> int:
    """Aproxima uma nota para a escala modal (empate resolve para baixo)."""
    allowed = scale_pitch_classes(root_pc, mode)
    pitch = int(midi_pitch)
    if pitch % 12 in allowed:
        return pitch
    for delta in range(1, 7):
        low = pitch - delta
        if low >= LIMITS["pitch"][0] and low % 12 in allowed:
            return low
        high = pitch + delta
        if high <= LIMITS["pitch"][1] and high % 12 in allowed:
            return high
    return pitch


def snap_pitch_into_range(pitch: int, root_pc: int, mode: str, low: int, high: int) -> int:
    """Escolhe a altura da escala mais próxima **dentro** de ``[low, high]``.

    Diferente de ``snap_to_scale`` + ``clamp``, o resultado sempre pertence ao
    modo. O encaixe por oitavas é feito primeiro, depois a procura é limitada à
    tessitura do papel.
    """
    low, high = int(min(low, high)), int(max(low, high))
    allowed = scale_pitch_classes(root_pc, mode)
    pitch = int(pitch)
    while pitch < low:
        pitch += 12
    while pitch > high:
        pitch -= 12
    if low <= pitch <= high and pitch % 12 in allowed:
        return pitch
    candidates = [
        value for value in range(low, high + 1) if value % 12 in allowed and 24 <= value <= 108
    ]
    if not candidates:
        return int(clamp(pitch, low, high))
    return min(candidates, key=lambda value: (abs(value - pitch), value))


def scale_notes(root_pc: int, mode: str, octave: int = 4) -> list[int]:
    """Notas MIDI da escala numa oitava (octave=4 -> C4=60 no início)."""
    base = 12 * (octave + 1) + int(root_pc)
    return [base + interval for interval in mode_intervals(mode)]


def degree_to_pitch(root_pc: int, mode: str, degree: int, octave: int = 4) -> int:
    """Pitch MIDI de um grau (1..n) do modo, com oitavas relativas."""
    intervals = mode_intervals(mode)
    if not supports_degree(mode, degree):
        raise ValueError(f"grau {degree} não existe em {mode} ({len(intervals)} graus)")
    index = (int(degree) - 1) % len(intervals)
    octave_shift = (int(degree) - 1) // len(intervals)
    base = 12 * (octave + 1) + int(root_pc)
    return base + intervals[index] + 12 * octave_shift


# ---------------------------------------------------------------------------
# Correções determinísticas
# ---------------------------------------------------------------------------


def enforce_monophonic(events: Iterable[NoteEvent], min_duration: float = 0.0625) -> list[NoteEvent]:
    """Impede sobreposição de notas em canais melódicos monofônicos."""
    ordered = sorted(events, key=lambda event: (round(event.start_beat, 6), -event.pitch, -event.velocity))
    cleaned: list[NoteEvent] = []
    for event in ordered:
        current = NoteEvent(
            pitch=int(event.pitch),
            start_beat=round(float(event.start_beat), 6),
            duration_beats=round(float(event.duration_beats), 6),
            velocity=int(event.velocity),
        )
        if cleaned and abs(current.start_beat - cleaned[-1].start_beat) < 1e-6:
            continue  # colisão exata: mantém a nota mais aguda
        while cleaned:
            previous = cleaned[-1]
            if previous.end_beat() <= current.start_beat + 1e-6:
                break
            new_duration = round(current.start_beat - previous.start_beat, 6)
            if new_duration >= min_duration:
                previous.duration_beats = new_duration
                break
            cleaned.pop()
        cleaned.append(current)
    return cleaned


def _note_percussion_priority(note: NoteEvent) -> int:
    family = DRUM_FAMILY.get(int(note.pitch), 4)
    return PERCUSSION_FAMILY_PRIORITY.get(family, 20) + DRUM_PRIORITY.get(int(note.pitch), 0) / 1000.0


def enforce_percussion(events: Iterable[NoteEvent], min_duration: float = 0.03125) -> list[NoteEvent]:
    """Mantém a percussão monofônica preservando bumbo/caixa antes de chimbais."""
    ordered = sorted(
        events,
        key=lambda event: (round(event.start_beat, 6), -_note_percussion_priority(event), -event.velocity),
    )
    cleaned: list[NoteEvent] = []
    for event in ordered:
        current = NoteEvent(
            pitch=int(event.pitch),
            start_beat=round(float(event.start_beat), 6),
            duration_beats=round(float(event.duration_beats), 6),
            velocity=int(event.velocity),
        )
        if cleaned and abs(current.start_beat - cleaned[-1].start_beat) < 1e-6:
            continue
        while cleaned:
            previous = cleaned[-1]
            if previous.end_beat() <= current.start_beat + 1e-6:
                break
            new_duration = round(current.start_beat - previous.start_beat, 6)
            if new_duration >= min_duration:
                previous.duration_beats = new_duration
                break
            cleaned.pop()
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
    pitches = sorted({int(pitch) for pitch in chord_pitches})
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


def expand_arps(comp: CompositionBlueprint) -> list[dict[str, str]]:
    """Expande ``chords_for_arp`` no próprio blueprint, consumindo os blocos."""
    fixes: list[dict[str, str]] = []
    for track in comp.tracks:
        if not track.chords_for_arp:
            continue
        generated: list[NoteEvent] = []
        average_velocity = int(sum(note.velocity for note in track.notes) / max(1, len(track.notes))) if track.notes else 80
        step = float(track.arp_step_beats or 0.125)
        for chord in track.chords_for_arp:
            start = max(0.0, float(chord.start_beat))
            duration = min(float(chord.duration_beats), max(0.0, total_beats(comp.brief) - start))
            generated.extend(
                expand_chiptune_arpeggio(
                    chord.pitches,
                    start,
                    duration,
                    step_beats=step,
                    velocity=int(clamp(average_velocity, 60, 100)),
                )
            )
        if generated:
            track.notes.extend(generated)
            fixes.append(
                {
                    "path": f"tracks/{track.name}/chords_for_arp",
                    "message": f"{len(generated)} notas de arpejo geradas (passo {step})",
                }
            )
        track.chords_for_arp = []
    return fixes


def _nearest_drum(pitch: int, *, family: int | None = None) -> int:
    candidates = sorted(VALID_DRUM_NOTES)
    if family is not None:
        family_candidates = [value for value in candidates if DRUM_FAMILY.get(value) == family]
        if family_candidates:
            candidates = family_candidates
    return min(candidates, key=lambda candidate: (abs(candidate - int(pitch)), candidate))


def _role_range(style: str, role: str) -> tuple[int, int]:
    profile = STYLE_PROFILE[style]
    override = (profile.get("pitch_range") or {}).get(role)
    if override:
        return int(override[0]), int(override[1])
    low, high = NOTE_RANGES.get(role, (24, 108))
    if style in ("nes_8bit", "gb_8bit"):
        if role == "bass":
            low, high = 36, 60
        elif role == "lead":
            low, high = 45, 96
        elif role == "harmony_arp":
            low, high = 43, 96
    return int(low), int(high)


def _allowed_roles(style: str) -> tuple[str, ...]:
    return tuple(STYLE_PROFILE[style]["roles"])


def _channel_map(style: str, tracks: list[TrackScore]) -> dict[str, TrackScore]:
    return {track.role: track for track in tracks}


def _allocate_roles(
    tracks: list[TrackScore], style: str, fixes: list[dict[str, str]]
) -> list[TrackScore]:
    """Garante um papel/canal válido, sem transformar melodia em percussão."""
    allowed = _allowed_roles(style)
    ordered = sorted(tracks, key=lambda track: (-ROLE_PRIORITY.get(track.role, 50), -len(track.notes), track.name))
    kept: list[TrackScore] = []
    used: set[str] = set()
    for track in ordered:
        role = track.role
        if role in allowed and role not in used:
            used.add(role)
            kept.append(track)
            continue
        candidates: list[str] = []
        if role in allowed:
            candidates = [role]
        else:
            for substitute in ROLE_SUBSTITUTES.get(role, ()):
                candidates.append(substitute)
        replacement = next((candidate for candidate in candidates if candidate in allowed and candidate not in used), None)
        if replacement is None:
            fixes.append(
                {
                    "path": f"tracks/{track.name}",
                    "message": f"pista {track.name!r} descartada: papel {role!r} não tem canal livre em {style}",
                }
            )
            continue
        fixes.append(
            {
                "path": f"tracks/{track.name}/role",
                "message": f"papel {role!r} -> {replacement!r} (canal compatível livre)",
            }
        )
        track.role = replacement
        used.add(replacement)
        kept.append(track)
    order = {role: index for index, role in enumerate(allowed)}
    kept.sort(key=lambda track: order.get(track.role, 99))
    return kept


def _trim_tracks(
    tracks: list[TrackScore], style: str, fixes: list[dict[str, str]]
) -> list[TrackScore]:
    profile = STYLE_PROFILE[style]
    max_tracks = int(profile["max_tracks"])
    kept = list(tracks)
    if style == "genesis_16bit" and any(track.role == "drums" for track in kept):
        melodic = [track for track in kept if track.role != "drums"]
        melodic = sorted(melodic, key=lambda track: (-ROLE_PRIORITY.get(track.role, 50), -len(track.notes)))
        for dropped in melodic[5:]:
            fixes.append(
                {
                    "path": f"tracks/{dropped.name}",
                    "message": "removida: DAC ocupa o FM6, sobram 5 canais FM melódicos",
                }
            )
        kept = [track for track in kept if track not in melodic[5:]]
    if len(kept) > max_tracks:
        ranked = sorted(kept, key=lambda track: (-ROLE_PRIORITY.get(track.role, 50), -len(track.notes), track.name))
        for dropped in ranked[max_tracks:]:
            fixes.append(
                {
                    "path": f"tracks/{dropped.name}",
                    "message": f"removida: limite de {max_tracks} pistas do chip",
                }
            )
        kept = ranked[:max_tracks]
    allowed = _allowed_roles(style)
    order = {role: index for index, role in enumerate(allowed)}
    kept.sort(key=lambda track: order.get(track.role, 99))
    return kept


def _max_polyphony(comp: CompositionBlueprint) -> tuple[int, float]:
    events: list[tuple[float, int]] = []
    for track in comp.tracks:
        for note in track.notes:
            events.append((note.start_beat, 1))
            events.append((note.end_beat(), -1))
    events.sort(key=lambda item: (item[0], item[1]))
    active = 0
    peak = 0
    peak_time = 0.0
    for time, delta in events:
        active += delta
        if active > peak:
            peak = active
            peak_time = time
    return peak, peak_time


def _note_keep_priority(track: TrackScore, note: NoteEvent) -> float:
    base = ROLE_PRIORITY.get(track.role, 50)
    if track.role == "drums":
        base += _note_percussion_priority(note)
    return base + note.velocity / 1000.0 + note.pitch / 100000.0


def apply_voice_budget(
    comp: CompositionBlueprint, budget: int, fixes: list[dict[str, str]] | None = None
) -> CompositionBlueprint:
    """Corta notas de menor prioridade quando a polifonia excede as vozes do chip."""
    fixes = fixes if fixes is not None else []
    peak, _ = _max_polyphony(comp)
    if peak <= budget:
        return comp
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
            "priority": _note_keep_priority(comp.tracks[track_index], note),
            "start": note.start_beat,
            "pitch": note.pitch,
        }
        guard = 0
        while len(active) > budget and guard < 1024:
            guard += 1
            victim_key, _meta = min(
                active.items(), key=lambda item: (item[1]["priority"], item[1]["pitch"])
            )
            victim_track, victim_note = victim_key
            victim = comp.tracks[victim_track].notes[victim_note]
            if _meta["start"] >= time - 1e-9:
                dropped.add(victim_key)
                fixes.append(
                    {
                        "path": f"tracks/{comp.tracks[victim_track].name}/notes",
                        "message": f"nota {victim.pitch} removida (polifonia > {budget} vozes)",
                    }
                )
            else:
                new_duration = round(time - victim.start_beat, 6)
                if new_duration >= 0.0625:
                    victim.duration_beats = new_duration
                    fixes.append(
                        {
                            "path": f"tracks/{comp.tracks[victim_track].name}/notes",
                            "message": f"nota {victim.pitch} encurtada até {time:.3f} (polifonia > {budget})",
                        }
                    )
                else:
                    dropped.add(victim_key)
                    fixes.append(
                        {
                            "path": f"tracks/{comp.tracks[victim_track].name}/notes",
                            "message": f"nota {victim.pitch} removida (polifonia > {budget})",
                        }
                    )
            active.pop(victim_key, None)
    for track_index, track in enumerate(comp.tracks):
        track.notes = [
            note for index, note in enumerate(track.notes) if (track_index, index) not in dropped
        ]
    return comp


def _allowed_layers(brief: Any, style: str) -> list[str]:
    profile = STYLE_PROFILE[style]
    if profile["layer_mode"] == "single":
        return ["exploration"]
    return list(brief.adaptive_layers) or list(LAYERS)


def sanitize_composition(comp: CompositionBlueprint) -> tuple[CompositionBlueprint, list[dict[str, str]]]:
    """Aplica todas as correções determinísticas; devolve (blueprint, correções)."""
    snapshot = CompositionBlueprint.from_dict(comp.to_dict())
    brief = snapshot.brief
    style = brief.style
    profile = STYLE_PROFILE[style]
    fixes: list[dict[str, str]] = []
    total = total_beats(brief)
    allowed_layers = _allowed_layers(brief, style)

    # 1) Expansão de arpejos (idempotente: consome os blocos).
    fixes.extend(expand_arps(snapshot))

    # 2) Papéis/canais e limite de pistas.
    snapshot.tracks = _allocate_roles(snapshot.tracks, style, fixes)
    snapshot.tracks = _trim_tracks(snapshot.tracks, style, fixes)

    # 3) Normalização nota a nota.
    valid_tracks: list[TrackScore] = []
    for track in snapshot.tracks:
        low, high = _role_range(style, track.role)
        kept: list[NoteEvent] = []
        for note in track.notes:
            if note.start_beat >= total - 1e-6:
                continue
            duration = min(note.duration_beats, total - note.start_beat)
            if duration <= 0.02:
                continue
            if track.role == "drums":
                if note.pitch not in VALID_DRUM_NOTES:
                    fixed = _nearest_drum(note.pitch, family=DRUM_FAMILY.get(int(note.pitch)))
                    fixes.append(
                        {
                            "path": f"tracks/{track.name}/notes",
                            "message": f"bateria {note.pitch} -> {fixed} (nota GM válida)",
                        }
                    )
                    note.pitch = fixed
            else:
                fixed = snap_pitch_into_range(note.pitch, brief.root_midi_pc, brief.mode, low, high)
                if fixed != note.pitch:
                    fixes.append(
                        {
                            "path": f"tracks/{track.name}/notes",
                            "message": f"nota {note.pitch} -> {fixed} (escala ∩ tessitura {low}-{high})",
                        }
                    )
                    note.pitch = fixed
            note.start_beat = round(max(0.0, note.start_beat), 6)
            note.duration_beats = round(duration, 6)
            note.velocity = int(clamp(note.velocity, 1, 127))
            kept.append(note)
        if profile["monophonic"]:
            before = len(kept)
            kept = enforce_percussion(kept) if track.role == "drums" else enforce_monophonic(kept)
            if len(kept) != before:
                fixes.append(
                    {
                        "path": f"tracks/{track.name}",
                        "message": f"{before - len(kept)} notas sobrepostas resolvidas (canal monofônico)",
                    }
                )
        # Panning e duty coerentes com o hardware.
        if profile.get("mono_output"):
            if track.pan != 0.0:
                fixes.append(
                    {
                        "path": f"tracks/{track.name}/pan",
                        "message": f"pan {track.pan} -> 0 (saída mono do {profile['chip']})",
                    }
                )
            track.pan = 0.0
        elif profile["hard_pan"]:
            if track.pan not in (-1.0, 0.0, 1.0):
                fixed_pan = min((-1.0, 0.0, 1.0), key=lambda value: abs(value - track.pan))
                fixes.append(
                    {
                        "path": f"tracks/{track.name}/pan",
                        "message": f"pan {track.pan} -> {fixed_pan} (rígido no DMG)",
                    }
                )
                track.pan = fixed_pan
        if track.nes_duty not in profile["duties"]:
            track.nes_duty = 0.25
        track.gm_program = int(clamp(track.gm_program, 0, 127))
        track.arp_step_beats = float(
            clamp(track.arp_step_beats, *LIMITS["arp_step_beats"])
        )
        if profile["layer_mode"] == "single":
            track.layer = "exploration"
        elif track.layer not in allowed_layers:
            track.layer = allowed_layers[0] if allowed_layers else "exploration"
        if kept:
            track.notes = kept
            valid_tracks.append(track)
    snapshot.tracks = valid_tracks

    if not snapshot.tracks:
        raise SchemaError("composição vazia após sanitização", [{"path": "tracks", "message": "sem notas"}])

    # 4) Orçamento de vozes do chip.
    apply_voice_budget(snapshot, int(profile["max_voices"]), fixes)
    snapshot.tracks = [track for track in snapshot.tracks if track.notes]
    if not snapshot.tracks:
        raise SchemaError("composição vazia após orçamento de vozes")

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


def _expanded_copy(comp: CompositionBlueprint) -> CompositionBlueprint:
    preview = CompositionBlueprint.from_dict(comp.to_dict())
    expand_arps(preview)
    return preview


def validate_composition(comp: CompositionBlueprint) -> list[Issue]:
    """Auditoria determinística completa de um blueprint (conta arpejos pendentes)."""
    issues: list[Issue] = []
    brief = comp.brief
    style = brief.style
    profile = STYLE_PROFILE[style]
    preview = _expanded_copy(comp)
    total = total_beats(brief)
    qpb = quarter_beats_per_bar(brief)
    allowed_roles = set(profile["roles"])

    if not preview.tracks:
        issues.append(Issue("error", "no_tracks", "blueprint sem pistas", "tracks"))

    if len(preview.tracks) > int(profile["max_tracks"]):
        issues.append(
            Issue(
                "error",
                "too_many_tracks",
                f"{len(preview.tracks)} pistas > {profile['max_tracks']} canais de {profile['label']}",
                "tracks",
            )
        )
    seen_roles: dict[str, int] = {}
    for track in preview.tracks:
        seen_roles[track.role] = seen_roles.get(track.role, 0) + 1
        if track.role not in ROLES:
            issues.append(Issue("error", "bad_role", f"papel inválido {track.role!r}", f"tracks/{track.name}"))
        elif track.role not in allowed_roles:
            issues.append(
                Issue(
                    "error",
                    "unsupported_role",
                    f"papel {track.role!r} não existe em {profile['chip']} (canais: {', '.join(profile['roles'])})",
                    f"tracks/{track.name}/role",
                )
            )
        if not track.notes:
            issues.append(Issue("warn", "empty_track", f"pista {track.name!r} sem notas", f"tracks/{track.name}"))
        if track.layer not in LAYERS:
            issues.append(Issue("warn", "bad_layer", f"camada inválida {track.layer!r}", f"tracks/{track.name}"))
        elif profile["layer_mode"] == "layered" and brief.adaptive_layers and track.layer not in brief.adaptive_layers:
            issues.append(
                Issue(
                    "warn",
                    "layer_not_in_brief",
                    f"{track.name!r}: camada {track.layer!r} não declarada no brief",
                    f"tracks/{track.name}/layer",
                )
            )
        if profile["hard_pan"] and track.pan not in (-1.0, 0.0, 1.0):
            issues.append(
                Issue(
                    "error",
                    "soft_pan_on_gb",
                    f"{track.name!r}: Game Boy usa panning rígido (-1/0/1)",
                    f"tracks/{track.name}/pan",
                )
            )
        if profile.get("mono_output") and track.pan != 0.0:
            issues.append(
                Issue(
                    "error",
                    "mono_chip_pan",
                    f"{track.name!r}: saída mono do {profile['chip']} exige pan 0",
                    f"tracks/{track.name}/pan",
                )
            )
        if style in ("nes_8bit", "gb_8bit") and track.nes_duty not in profile["duties"]:
            issues.append(
                Issue(
                    "error",
                    "bad_duty",
                    f"{track.name!r}: duty {track.nes_duty} não existe no {profile['chip']}",
                    f"tracks/{track.name}/nes_duty",
                )
            )
    for role, count in seen_roles.items():
        if count > 1 and profile["monophonic"]:
            issues.append(
                Issue(
                    "error",
                    "duplicate_channel",
                    f"papel {role!r} repetido em {count} pistas: só há um canal por papel no {profile['chip']}",
                    "tracks",
                )
            )
    if style in ("nes_8bit", "gb_8bit"):
        for required in ("lead", "bass"):
            if seen_roles.get(required, 0) != 1:
                issues.append(
                    Issue("error", "missing_channel", f"falta o canal obrigatório {required!r}", "tracks")
                )
    if style == "genesis_16bit" and seen_roles.get("drums", 0):
        melodic = sum(count for role, count in seen_roles.items() if role != "drums")
        if melodic > 5:
            issues.append(
                Issue(
                    "error",
                    "dac_channel_conflict",
                    f"{melodic} canais FM melódicos + DAC: o DAC ocupa o FM6 (máx. 5 FM)",
                    "tracks",
                )
            )
        if seen_roles.get("drums", 0) > 1:
            issues.append(Issue("error", "duplicate_channel", "mais de uma pista de DAC", "tracks"))

    # Notas: escala, registo, sobreposição, loop
    scale_pcs = scale_pitch_classes(brief.root_midi_pc, brief.mode)
    out_of_scale = 0
    out_of_range = 0
    invalid_drums = 0
    overlaps = 0
    same_pitch_overlaps = 0
    beyond_loop = 0
    for track in preview.tracks:
        low, high = _role_range(style, track.role)
        ordered = sorted(track.notes, key=lambda note: (note.start_beat, note.pitch))
        for index, note in enumerate(ordered):
            if track.role not in ("drums", "percussion") and note.pitch % 12 not in scale_pcs:
                out_of_scale += 1
            if note.pitch < low or note.pitch > high:
                out_of_range += 1
            if track.role == "drums" and note.pitch not in VALID_DRUM_NOTES:
                invalid_drums += 1
            if note.start_beat + note.duration_beats > total + 1e-6:
                beyond_loop += 1
            if index:
                previous = ordered[index - 1]
                if previous.pitch == note.pitch and previous.end_beat() > note.start_beat + 1e-6:
                    same_pitch_overlaps += 1
                if profile["monophonic"]:
                    if previous.end_beat() > note.start_beat + 1e-6 and previous.start_beat < note.start_beat - 1e-6:
                        overlaps += 1
                    elif abs(previous.start_beat - note.start_beat) < 1e-6:
                        overlaps += 1
        if ordered:
            first = ordered[0]
            last = max(ordered, key=lambda note: note.end_beat())
            if track.role in ("lead", "harmony_arp") and brief.loop_type == "loop":
                if brief.intro_bars == 0 and first.start_beat > 0.5:
                    issues.append(
                        Issue(
                            "warn",
                            "loop_starts_with_silence",
                            f"{track.name!r}: loop começa em silêncio ({first.start_beat:.2f} semínimas)",
                            f"tracks/{track.name}",
                        )
                    )
                if last.end_beat() < total - 0.5:
                    issues.append(
                        Issue(
                            "warn",
                            "loop_ends_early",
                            f"{track.name!r}: termina {total - last.end_beat():.2f} semínimas antes do fim",
                            f"tracks/{track.name}",
                        )
                    )
        if track.role == "lead" and track.notes:
            for bar in range(brief.intro_bars + brief.loop_bars):
                bar_start = bar * qpb
                bar_end = bar_start + qpb
                if not any(note.start_beat < bar_end and note.end_beat() > bar_start for note in track.notes):
                    issues.append(
                        Issue(
                            "warn",
                            "empty_bar",
                            f"lead sem notas no compasso {bar + 1}",
                            f"tracks/{track.name}",
                        )
                    )
    if out_of_scale:
        issues.append(Issue("error", "out_of_scale", f"{out_of_scale} notas fora de {brief.mode} (root pc {brief.root_midi_pc})", "tracks"))
    if out_of_range:
        issues.append(Issue("warn", "out_of_range", f"{out_of_range} notas fora do registo do papel", "tracks"))
    if invalid_drums:
        issues.append(Issue("warn", "invalid_drums", f"{invalid_drums} notas de bateria fora do mapa GM 35-59", "tracks"))
    if overlaps:
        issues.append(Issue("error", "overlap", f"{overlaps} sobreposições de notas num canal monofônico", "tracks"))
    if same_pitch_overlaps:
        issues.append(Issue("warn", "same_pitch_overlap", f"{same_pitch_overlaps} notas repetidas antes do fim da anterior", "tracks"))
    if beyond_loop:
        issues.append(Issue("error", "beyond_loop", f"{beyond_loop} notas ultrapassam o fim do loop", "tracks"))

    peak, peak_time = _max_polyphony(preview)
    if peak > int(profile["max_voices"]):
        issues.append(
            Issue(
                "error",
                "polyphony",
                f"pico de {peak} vozes simultâneas > {profile['max_voices']} do {profile['chip']} "
                f"(em {peak_time:.2f} semínimas)",
                "tracks",
            )
        )

    for symbol in brief.chord_progression:
        if parse_chord_symbol(symbol) is None:
            issues.append(Issue("error", "bad_chord", f"cifra não reconhecida: {symbol!r}", "brief/chord_progression"))
        elif not chord_supported(symbol, brief.mode):
            issues.append(
                Issue(
                    "error",
                    "unsupported_degree",
                    f"grau de {symbol!r} não existe em {brief.mode} ({mode_degree_count(brief.mode)} graus)",
                    "brief/chord_progression",
                )
            )

    note_count = preview.notes_by_beat()
    arp_blocks = sum(len(track.chords_for_arp) for track in comp.tracks)
    melodic_notes = sum(len(track.notes) for track in preview.tracks if track.role in ("lead", "counter"))
    if note_count == 0 and arp_blocks == 0:
        issues.append(Issue("error", "no_notes", "composição sem notas", "tracks"))
    elif note_count < 8:
        issues.append(Issue("warn", "too_sparse", f"apenas {note_count} notas", "tracks"))
    total_duration = total * 60.0 / brief.bpm
    density = melodic_notes / max(total_duration, 0.1)
    if density > 12:
        issues.append(Issue("warn", "too_dense", f"densidade melódica {density:.1f} notas/s", "tracks"))

    if brief.loop_type == "loop" and brief.intro_bars == 0 and brief.loop_bars < 4:
        issues.append(Issue("warn", "short_loop", "loop muito curto para música de fundo", "brief"))
    if brief.loop_type == "one_shot" and brief.intro_bars + brief.loop_bars > 8:
        issues.append(Issue("warn", "long_one_shot", "vinheta com mais de 8 compassos", "brief"))
    if arp_blocks:
        issues.append(Issue("info", "arp_pending", "arpejos pendentes contabilizados na validação", "tracks"))

    severity_order = {"error": 0, "warn": 1, "info": 2}
    issues.sort(key=lambda issue: (severity_order.get(issue.severity, 9), issue.code, issue.path))
    return issues


def score_issues(issues: Iterable[Issue]) -> dict[str, Any]:
    issues = list(issues)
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
    preview = _expanded_copy(comp)
    total = total_beats(brief)
    peak, peak_time = _max_polyphony(preview)
    per_track: list[dict[str, Any]] = []
    for track in preview.tracks:
        starts = [note.start_beat for note in track.notes]
        per_track.append(
            {
                "name": track.name,
                "role": track.role,
                "layer": track.layer,
                "notes": len(track.notes),
                "first_beat": round(min(starts), 3) if starts else None,
                "last_beat": round(max(note.end_beat() for note in track.notes), 3) if track.notes else None,
            }
        )
    duration_seconds = round(total * 60.0 / brief.bpm, 3)
    return {
        "title": brief.title,
        "style": brief.style,
        "bpm": brief.bpm,
        "measure": brief.measure,
        "duration_seconds": duration_seconds,
        "total_quarters": total,
        "loop_start_quarter": round(loop_start_beat(brief), 4),
        "tracks": per_track,
        "notes": preview.notes_by_beat(),
        "peak_polyphony": peak,
        "peak_polyphony_at": round(peak_time, 3),
        "density_notes_per_second": round(preview.notes_by_beat() / max(duration_seconds, 0.1), 2),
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
                "Reduza o número de pistas: NES/GB têm 4 canais, Genesis 5 FM + DAC, SNES 8 vozes, orquestral 16 vozes."
            )
        elif issue.code in ("duplicate_channel", "dac_channel_conflict"):
            suggestions.append("Não repita canais: cada papel precisa de um canal físico livre; o DAC ocupa o FM6.")
        elif issue.code == "unsupported_role":
            suggestions.append("Use somente papéis que existem no chip-alvo; não escreva cordas/counter no NES.")
        elif issue.code == "out_of_scale":
            suggestions.append("Use apenas notas da escala declarada no brief.")
        elif issue.code == "unsupported_degree":
            suggestions.append("Use graus que existem no modo (pentatônica tem 5 graus; não use VII).")
        elif issue.code in ("overlap", "same_pitch_overlap"):
            suggestions.append("Em canais monofônicos, nunca sobreponha notas.")
        elif issue.code == "beyond_loop":
            suggestions.append("Todas as notas devem caber em (intro_bars + loop_bars) × compasso.")
        elif issue.code == "polyphony":
            suggestions.append("Respeite o limite de vozes simultâneas do chip.")
        elif issue.code == "missing_channel":
            suggestions.append("Inclua as pistas obrigatórias lead e bass.")
        elif issue.code in ("mono_chip_pan", "soft_pan_on_gb"):
            suggestions.append("Use pan 0 no NES e pan rígido (-1/0/1) somente no Game Boy.")
        elif issue.code == "no_notes":
            suggestions.append("Preencha as notas: o blueprint chegou vazio.")
        else:
            suggestions.append(f"Corrija: {issue.message}")
    seen: set[str] = set()
    unique: list[str] = []
    for item in suggestions:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


__all__ = [
    "Issue",
    "apply_voice_budget",
    "chord_root_pc",
    "chord_supported",
    "chord_tone_pcs",
    "degree_to_pitch",
    "enforce_monophonic",
    "enforce_percussion",
    "expand_arps",
    "expand_chiptune_arpeggio",
    "music_stats",
    "parse_chord_symbol",
    "repair_plan",
    "sanitize_composition",
    "scale_notes",
    "scale_pitch_classes",
    "score_issues",
    "snap_pitch_into_range",
    "snap_to_scale",
    "validate_composition",
]
