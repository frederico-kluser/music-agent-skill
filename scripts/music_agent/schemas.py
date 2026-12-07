"""Contratos tipados (estilo Pydantic v2, sem dependências) da music-agent-skill.

Tudo o que atravessa a fronteira LLM -> código é validado aqui antes de virar
áudio. Os mesmos dicionários de ``SCHEMA_*`` são enviados ao OpenRouter como
``response_format={"type": "json_schema", "json_schema": {"strict": true}}``,
garantindo *structured outputs* reais nos modelos que suportam o parâmetro.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable

# ---------------------------------------------------------------------------
# Constantes musicais e de hardware
# ---------------------------------------------------------------------------

STYLES: tuple[str, ...] = (
    "nes_8bit",
    "gb_8bit",
    "genesis_16bit",
    "snes_16bit",
    "orchestral_theme",
)

STYLE_ALIASES: dict[str, str] = {
    "nes": "nes_8bit",
    "8bit": "nes_8bit",
    "8-bit": "nes_8bit",
    "8_bit": "nes_8bit",
    "famicom": "nes_8bit",
    "2a03": "nes_8bit",
    "gameboy": "gb_8bit",
    "game_boy": "gb_8bit",
    "gb": "gb_8bit",
    "dmg": "gb_8bit",
    "genesis": "genesis_16bit",
    "megadrive": "genesis_16bit",
    "mega_drive": "genesis_16bit",
    "ym2612": "genesis_16bit",
    "fm": "genesis_16bit",
    "snes": "snes_16bit",
    "supernintendo": "snes_16bit",
    "spc700": "snes_16bit",
    "16bit_snes": "snes_16bit",
    "orchestral": "orchestral_theme",
    "orchestra": "orchestral_theme",
    "theme": "orchestral_theme",
    "16bit": "snes_16bit",
    "16_bit": "snes_16bit",
}

MODES: dict[str, tuple[int, ...]] = {
    "major": (0, 2, 4, 5, 7, 9, 11),
    "minor": (0, 2, 3, 5, 7, 8, 10),
    "dorian": (0, 2, 3, 5, 7, 9, 10),
    "phrygian": (0, 1, 3, 5, 7, 8, 10),
    "lydian": (0, 2, 4, 6, 7, 9, 11),
    "mixolydian": (0, 2, 4, 5, 7, 9, 10),
    "harmonic_minor": (0, 2, 3, 5, 7, 8, 11),
    "phrygian_dominant": (0, 1, 4, 5, 7, 8, 10),
    "locrian": (0, 1, 3, 5, 6, 8, 10),
    "pentatonic_minor": (0, 3, 5, 7, 10),
}

MODE_PORTUGUESE: dict[str, str] = {
    "major": "Jônio/Maior",
    "minor": "Eólio/Menor natural",
    "dorian": "Dórico",
    "phrygian": "Frígio",
    "lydian": "Lídio",
    "mixolydian": "Mixolídio",
    "harmonic_minor": "Menor harmônica",
    "phrygian_dominant": "Frígio dominante",
    "locrian": "Lócrio",
    "pentatonic_minor": "Pentatônica menor",
}

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")

ROLES: tuple[str, ...] = (
    "lead",
    "harmony_arp",
    "bass",
    "drums",
    "pad",
    "counter",
    "strings",
    "percussion",
)

LAYERS: tuple[str, ...] = ("exploration", "tension", "combat")

LOOP_TYPES: tuple[str, ...] = ("loop", "one_shot")

#: Prioridade usada quando é preciso cortar vozes/tracks para respeitar o chip
#: (quanto maior, mais importante para a identidade do tema).
ROLE_PRIORITY: dict[str, int] = {
    "drums": 100,
    "lead": 90,
    "bass": 80,
    "harmony_arp": 70,
    "counter": 60,
    "strings": 55,
    "percussion": 50,
    "pad": 40,
}

#: Faixa de MIDI confortável por papel (a validação avisa quando estoura).
NOTE_RANGES: dict[str, tuple[int, int]] = {
    "lead": (45, 100),
    "harmony_arp": (43, 100),
    "bass": (24, 62),
    "drums": (35, 59),
    "pad": (36, 88),
    "counter": (40, 100),
    "strings": (36, 88),
    "percussion": (35, 68),
}

#: Mapa de bateria General MIDI — usado pelos validadores e pelo compositor.
DRUM_MAP: dict[str, int] = {
    "kick": 36,
    "kick2": 35,
    "snare": 38,
    "rim": 37,
    "clap": 39,
    "hat": 42,
    "hat_closed": 42,
    "hat_open": 46,
    "ride": 51,
    "crash": 49,
    "tom_low": 41,
    "tom_mid": 47,
    "tom_high": 50,
    "cowbell": 56,
    "tambourine": 54,
}
VALID_DRUM_NOTES: frozenset[int] = frozenset(range(35, 60))

#: Perfil de hardware por estilo. É a fonte única usada pelo compositor,
#: validadores, sintetizador e documentação de importação.
STYLE_PROFILE: dict[str, dict[str, Any]] = {
    "nes_8bit": {
        "label": "NES / Famicom — Ricoh 2A03 (8-bit)",
        "chip": "Ricoh 2A03 APU",
        "max_tracks": 4,
        "max_voices": 4,
        "monophonic": True,
        "hard_pan": False,
        "reverb": False,
        "lowpass_hz": 14000,
        "bpm_range": (60, 190),
        "duties": (0.125, 0.25, 0.5),
        "roles": ("lead", "harmony_arp", "bass", "drums"),
        "channel_map": ("pulse1", "pulse2", "triangle", "noise"),
        "layer_mode": "single",
    },
    "gb_8bit": {
        "label": "Game Boy DMG-01 (8-bit portátil)",
        "chip": "Sharp LR35902 APU",
        "max_tracks": 4,
        "max_voices": 4,
        "monophonic": True,
        "hard_pan": True,
        "reverb": False,
        "lowpass_hz": 12000,
        "bpm_range": (60, 185),
        "duties": (0.125, 0.25, 0.5),
        "roles": ("lead", "harmony_arp", "bass", "drums"),
        "channel_map": ("pulse1", "pulse2", "wave", "noise"),
        "layer_mode": "single",
    },
    "genesis_16bit": {
        "label": "Mega Drive / Genesis — YM2612 + SN76489 (16-bit FM)",
        "chip": "Yamaha YM2612 (6 canais FM) + PSG SN76489",
        "max_tracks": 7,
        "max_voices": 7,
        "monophonic": True,
        "hard_pan": False,
        "reverb": False,
        "lowpass_hz": 16000,
        "bpm_range": (80, 200),
        "duties": (0.125, 0.25, 0.5),
        "roles": ("lead", "bass", "harmony_arp", "pad", "counter", "drums"),
        "channel_map": ("fm1", "fm2", "fm3", "fm4", "fm5", "fm6", "dac"),
        "layer_mode": "layered",
    },
    "snes_16bit": {
        "label": "Super Nintendo — SPC700 + S-DSP (16-bit por amostras)",
        "chip": "Sony SPC700 + S-DSP (8 vozes, BRR 32 kHz)",
        "max_tracks": 8,
        "max_voices": 8,
        "monophonic": False,
        "hard_pan": False,
        "reverb": True,
        "lowpass_hz": 11000,
        "bpm_range": (70, 175),
        "duties": (0.125, 0.25, 0.5),
        "roles": ("lead", "harmony_arp", "bass", "pad", "counter", "strings", "drums"),
        "channel_map": ("v1", "v2", "v3", "v4", "v5", "v6", "v7", "v8"),
        "layer_mode": "layered",
    },
    "orchestral_theme": {
        "label": "Tema orquestral / trilha moderna (SoundFont ou DSP)",
        "chip": "Síntese por amostras / orquestra virtual",
        "max_tracks": 12,
        "max_voices": 16,
        "monophonic": False,
        "hard_pan": False,
        "reverb": True,
        "lowpass_hz": 18000,
        "bpm_range": (50, 190),
        "duties": (0.125, 0.25, 0.5),
        "roles": (
            "lead",
            "harmony_arp",
            "bass",
            "pad",
            "counter",
            "strings",
            "drums",
            "percussion",
        ),
        "channel_map": tuple(f"v{i}" for i in range(1, 17)),
        "layer_mode": "layered",
    },
}

#: Programa General MIDI sugerido por papel para os estilos com amostras.
DEFAULT_GM: dict[str, int] = {
    "lead": 73,       # flute
    "harmony_arp": 46,  # harp
    "bass": 33,       # electric bass (finger)
    "pad": 52,        # choir aahs
    "counter": 60,    # french horn
    "strings": 48,    # string ensemble 1
    "drums": 0,       # canal 10 (percussão)
    "percussion": 47,  # timpani
}

#: Programas GM para a estética Genesis FM (o sintetizador FM mapeia por papel).
DEFAULT_GM_GENESIS: dict[str, int] = {
    "bass": 36,       # slap bass
    "lead": 81,       # lead synth (square)
    "harmony_arp": 14,  # tubular bells
    "pad": 89,        # pad warm
    "counter": 62,    # synth brass
    "drums": 0,
    "percussion": 0,
}

SR_DEFAULT = 44100
TPQ_DEFAULT = 480

# Limites usados na validação dura (o schema enviado ao modelo é mais solto;
# estes limites são checados no código, que é a autoridade final).
LIMITS: dict[str, tuple[float, float]] = {
    "bpm": (60, 200),
    "beats_per_bar": (3, 7),
    "intro_bars": (0, 8),
    "loop_bars": (1, 32),
    "root_midi_pc": (0, 11),
    "pitch": (24, 108),
    "velocity": (1, 127),
    "gm_program": (0, 127),
    "duration_beats": (0.0, 64.0),
}

MODE_ARCHETYPES: tuple[dict[str, str], ...] = (
    {
        "scene": "Mundo celestial / magia / voo",
        "mode": "lydian",
        "bpm": "90-115",
        "texture": "arpejos cintilantes, harpa/sino, melodia flutuante",
        "layers": "exploration: pad+arpejo; tension: melodia; combat: percussão leve",
    },
    {
        "scene": "Vila inicial / menu heroico",
        "mode": "major",
        "bpm": "100-124",
        "texture": "baixo saltitante, contraponto leve, motivo memorável",
        "layers": "exploration: violão/harpa+baixo; tension: flauta/pulse; combat: percussão",
    },
    {
        "scene": "Overworld / estrada / aventura",
        "mode": "mixolydian",
        "bpm": "120-138",
        "texture": "ritmo propulsivo, fanfarra de metais/pulse",
        "layers": "exploration: tema a pé; combat: percussão marcial + dobra de metais",
    },
    {
        "scene": "Floresta antiga / masmorra / cyberpunk",
        "mode": "dorian",
        "bpm": "95-122",
        "texture": "melancólico e resoluto, ostinato no baixo, acorde IV maior",
        "layers": "exploration: ostinato+pad; tension: melodia; combat: bateria eletrônica",
    },
    {
        "scene": "Batalha épica / ruínas / drama",
        "mode": "minor",
        "bpm": "132-156",
        "texture": "progressões i-VI-VII-i, semicolcheias no baixo, contramelodia",
        "layers": "exploration: base+baixo; tension: cordas; combat: lead+bateria cheia",
    },
    {
        "scene": "Deserto / catacumba / chefe sinistro",
        "mode": "phrygian_dominant",
        "bpm": "140-172",
        "texture": "intervalo b2 tenso, cromatismo agressivo, arpejos rápidos",
        "layers": "fase 1: base rítmica; fase 2: dobra de oitava + arpejo + bateria dobrada",
    },
    {
        "scene": "Horror cósmico / abismo",
        "mode": "locrian",
        "bpm": "60-85",
        "texture": "trítonos, notas longas sustentadas, ruído atmosférico",
        "layers": "exploration: drone grave; tension: dissonâncias agudas",
    },
    {
        "scene": "Vitória / game over / item",
        "mode": "major",
        "bpm": "120-145",
        "texture": "curto, 2 a 4 compassos, one-shot sem loop",
        "layers": "arquivo avulso sem tags de loop",
    },
)

SCHEMA_VERSION = 1


# ---------------------------------------------------------------------------
# Utilitários
# ---------------------------------------------------------------------------


class SchemaError(ValueError):
    """Erro fatal de contrato: o JSON não pode ser usado como blueprint."""

    def __init__(self, message: str, errors: list[dict[str, str]] | None = None):
        super().__init__(message)
        self.errors = errors or []


def slugify(text: str, max_len: int = 48) -> str:
    """Converte um título em nome de ficheiro seguro (ASCII, kebab-case)."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    text = re.sub(r"-{2,}", "-", text)
    return (text[:max_len].strip("-") or "tema")


def mode_defaults(style: str) -> dict[str, Any]:
    style = normalize_style(style)
    profile = STYLE_PROFILE[style]
    layered = profile["layer_mode"] == "layered"
    return {
        "beats_per_bar": 4,
        "intro_bars": 2,
        "loop_bars": 16 if layered else 8,
        "loop_type": "loop",
        "adaptive_layers": list(LAYERS) if layered else [],
        "chord_progression": ["i", "VI", "III", "VII"] if "minor" in style else ["I", "V", "vi", "IV"],
        "leitmotif_intervals": [0, 4, 7, 12],
    }


def normalize_style(style: str, default: str = "nes_8bit") -> str:
    key = (style or "").strip().lower()
    if key in STYLES:
        return key
    if key in STYLE_ALIASES:
        return STYLE_ALIASES[key]
    # "mega drive", "game boy", "8 bit" -> "mega_drive", "game_boy", "8_bit"
    normalized = re.sub(r"[\s\-]+", "_", key)
    if normalized in STYLE_ALIASES:
        return STYLE_ALIASES[normalized]
    return STYLE_ALIASES.get(key.replace(" ", ""), default)


def is_layered(style: str) -> bool:
    return STYLE_PROFILE[normalize_style(style)]["layer_mode"] == "layered"


def total_beats(brief: "MusicalBrief") -> float:
    return float((brief.intro_bars + brief.loop_bars) * brief.beats_per_bar)


def loop_start_beat(brief: "MusicalBrief") -> float:
    return float(brief.intro_bars * brief.beats_per_bar)


# ---------------------------------------------------------------------------
# Modelos
# ---------------------------------------------------------------------------


@dataclass
class NoteEvent:
    pitch: int
    start_beat: float
    duration_beats: float
    velocity: int = 95

    def end_beat(self) -> float:
        return self.start_beat + self.duration_beats

    def to_dict(self) -> dict[str, Any]:
        return {
            "pitch": int(self.pitch),
            "start_beat": round(float(self.start_beat), 6),
            "duration_beats": round(float(self.duration_beats), 6),
            "velocity": int(self.velocity),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NoteEvent":
        return cls(
            pitch=int(data.get("pitch", 60)),
            start_beat=float(data.get("start_beat", 0.0)),
            duration_beats=float(data.get("duration_beats", 0.5)),
            velocity=int(data.get("velocity", 95)),
        )


@dataclass
class ChordBlock:
    pitches: list[int]
    start_beat: float
    duration_beats: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "pitches": [int(p) for p in self.pitches],
            "start_beat": round(float(self.start_beat), 6),
            "duration_beats": round(float(self.duration_beats), 6),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChordBlock":
        return cls(
            pitches=[int(p) for p in data.get("pitches", [])],
            start_beat=float(data.get("start_beat", 0.0)),
            duration_beats=float(data.get("duration_beats", 1.0)),
        )


@dataclass
class TrackScore:
    name: str
    role: str
    layer: str = "exploration"
    gm_program: int = 80
    nes_duty: float = 0.25
    pan: float = 0.0
    notes: list[NoteEvent] = field(default_factory=list)
    chords_for_arp: list[ChordBlock] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "role": self.role,
            "layer": self.layer,
            "gm_program": int(self.gm_program),
            "nes_duty": float(self.nes_duty),
            "pan": round(float(self.pan), 4),
            "notes": [n.to_dict() for n in self.notes],
            "chords_for_arp": [c.to_dict() for c in self.chords_for_arp],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TrackScore":
        return cls(
            name=str(data.get("name") or "track"),
            role=str(data.get("role") or "lead"),
            layer=str(data.get("layer") or "exploration"),
            gm_program=int(data.get("gm_program", 80)),
            nes_duty=float(data.get("nes_duty", 0.25)),
            pan=float(data.get("pan", 0.0)),
            notes=[NoteEvent.from_dict(n) for n in data.get("notes", []) or []],
            chords_for_arp=[ChordBlock.from_dict(c) for c in data.get("chords_for_arp", []) or []],
        )


@dataclass
class MusicalBrief:
    title: str
    style: str
    bpm: int
    beats_per_bar: int = 4
    intro_bars: int = 2
    loop_bars: int = 8
    root_midi_pc: int = 0
    mode: str = "major"
    chord_progression: list[str] = field(default_factory=lambda: ["I", "V", "vi", "IV"])
    leitmotif_intervals: list[int] = field(default_factory=lambda: [0, 4, 7, 12])
    arrangement_notes: str = ""
    loop_type: str = "loop"
    adaptive_layers: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "style": self.style,
            "bpm": int(self.bpm),
            "beats_per_bar": int(self.beats_per_bar),
            "intro_bars": int(self.intro_bars),
            "loop_bars": int(self.loop_bars),
            "root_midi_pc": int(self.root_midi_pc),
            "mode": self.mode,
            "chord_progression": list(self.chord_progression),
            "leitmotif_intervals": [int(i) for i in self.leitmotif_intervals],
            "arrangement_notes": self.arrangement_notes,
            "loop_type": self.loop_type,
            "adaptive_layers": list(self.adaptive_layers),
        }

    def model_dump_json(self, **kwargs: Any) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, **kwargs)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MusicalBrief":
        return cls(
            title=str(data.get("title") or "Tema sem título"),
            style=normalize_style(str(data.get("style") or "nes_8bit")),
            bpm=int(data.get("bpm", 120)),
            beats_per_bar=int(data.get("beats_per_bar", 4)),
            intro_bars=int(data.get("intro_bars", 2)),
            loop_bars=int(data.get("loop_bars", 8)),
            root_midi_pc=int(data.get("root_midi_pc", 0)),
            mode=str(data.get("mode") or "major"),
            chord_progression=[str(c) for c in data.get("chord_progression") or ["I", "V", "vi", "IV"]],
            leitmotif_intervals=[int(i) for i in data.get("leitmotif_intervals") or [0, 4, 7, 12]],
            arrangement_notes=str(data.get("arrangement_notes") or ""),
            loop_type=str(data.get("loop_type") or "loop"),
            adaptive_layers=[str(x) for x in (data.get("adaptive_layers") or [])],
        )


@dataclass
class CompositionBlueprint:
    brief: MusicalBrief
    tracks: list[TrackScore] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"brief": self.brief.to_dict(), "tracks": [t.to_dict() for t in self.tracks]}

    def model_dump_json(self, **kwargs: Any) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, **kwargs)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CompositionBlueprint":
        return cls(
            brief=MusicalBrief.from_dict(data.get("brief") or {}),
            tracks=[TrackScore.from_dict(t) for t in (data.get("tracks") or [])],
        )

    def notes_by_beat(self) -> float:
        return sum(len(t.notes) for t in self.tracks)


@dataclass
class AudioCritique:
    approved: bool
    score_1_to_10: int
    melody_feedback: str
    harmony_and_chip_feedback: str
    rhythm_and_loop_feedback: str
    actionable_fixes: list[str] = field(default_factory=list)
    # Metadados acrescentados pela skill (não fazem parte do schema do LLM):
    source: str = ""
    model: str = ""
    measured: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": bool(self.approved),
            "score_1_to_10": int(self.score_1_to_10),
            "melody_feedback": self.melody_feedback,
            "harmony_and_chip_feedback": self.harmony_and_chip_feedback,
            "rhythm_and_loop_feedback": self.rhythm_and_loop_feedback,
            "actionable_fixes": list(self.actionable_fixes),
            "source": self.source,
            "model": self.model,
            "measured": self.measured,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AudioCritique":
        fixes = data.get("actionable_fixes") or []
        return cls(
            approved=bool(data.get("approved", False)),
            score_1_to_10=int(data.get("score_1_to_10", 1)),
            melody_feedback=str(data.get("melody_feedback") or ""),
            harmony_and_chip_feedback=str(data.get("harmony_and_chip_feedback") or ""),
            rhythm_and_loop_feedback=str(data.get("rhythm_and_loop_feedback") or ""),
            actionable_fixes=[str(f) for f in fixes],
            source=str(data.get("source") or ""),
            model=str(data.get("model") or ""),
            measured=dict(data.get("measured") or {}),
        )


# ---------------------------------------------------------------------------
# JSON Schemas (OpenRouter structured outputs, modo strict)
# ---------------------------------------------------------------------------


def _obj(properties: dict[str, Any], required: Iterable[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required if required is not None else properties.keys()),
        "additionalProperties": False,
    }


_NOTE_SCHEMA = _obj(
    {
        "pitch": {"type": "integer"},
        "start_beat": {"type": "number"},
        "duration_beats": {"type": "number"},
        "velocity": {"type": "integer"},
    }
)

_CHORD_SCHEMA = _obj(
    {
        "pitches": {"type": "array", "items": {"type": "integer"}},
        "start_beat": {"type": "number"},
        "duration_beats": {"type": "number"},
    }
)

_TRACK_SCHEMA = _obj(
    {
        "name": {"type": "string"},
        "role": {"type": "string", "enum": list(ROLES)},
        "layer": {"type": "string", "enum": list(LAYERS)},
        "gm_program": {"type": "integer"},
        "nes_duty": {"type": "number", "enum": [0.125, 0.25, 0.5]},
        "pan": {"type": "number"},
        "notes": {"type": "array", "items": _NOTE_SCHEMA},
        "chords_for_arp": {"type": "array", "items": _CHORD_SCHEMA},
    }
)

BRIEF_SCHEMA: dict[str, Any] = _obj(
    {
        "title": {"type": "string"},
        "style": {"type": "string", "enum": list(STYLES)},
        "bpm": {"type": "integer"},
        "beats_per_bar": {"type": "integer"},
        "intro_bars": {"type": "integer"},
        "loop_bars": {"type": "integer"},
        "root_midi_pc": {"type": "integer"},
        "mode": {"type": "string", "enum": list(MODES)},
        "chord_progression": {"type": "array", "items": {"type": "string"}},
        "leitmotif_intervals": {"type": "array", "items": {"type": "integer"}},
        "arrangement_notes": {"type": "string"},
        "loop_type": {"type": "string", "enum": list(LOOP_TYPES)},
        "adaptive_layers": {"type": "array", "items": {"type": "string", "enum": list(LAYERS)}},
    }
)

BLUEPRINT_SCHEMA: dict[str, Any] = _obj(
    {
        "brief": BRIEF_SCHEMA,
        "tracks": {"type": "array", "items": _TRACK_SCHEMA},
    }
)

CRITIQUE_SCHEMA: dict[str, Any] = _obj(
    {
        "approved": {"type": "boolean"},
        "score_1_to_10": {"type": "integer"},
        "melody_feedback": {"type": "string"},
        "harmony_and_chip_feedback": {"type": "string"},
        "rhythm_and_loop_feedback": {"type": "string"},
        "actionable_fixes": {"type": "array", "items": {"type": "string"}},
    }
)


# ---------------------------------------------------------------------------
# Validação / normalização
# ---------------------------------------------------------------------------


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        if isinstance(value, bool):
            return float(default)
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if isinstance(value, bool):
            return int(default)
        return int(round(float(value)))
    except (TypeError, ValueError):
        return int(default)


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def validate_brief(data: dict[str, Any]) -> tuple[MusicalBrief, list[dict[str, str]]]:
    """Normaliza e valida um brief; erros de estrutura são fatais (SchemaError)."""
    if not isinstance(data, dict):
        raise SchemaError("brief não é um objeto JSON", [{"path": "$", "message": "esperado objeto"}])
    errors: list[dict[str, str]] = []

    title = str(data.get("title") or "").strip()
    if not title:
        title = "Tema sem título"
        errors.append({"path": "brief.title", "message": "vazio; usando 'Tema sem título'"})
    if len(title) > 120:
        title = title[:120]

    style_raw = str(data.get("style") or "nes_8bit")
    style = normalize_style(style_raw)
    if style != style_raw.lower():
        errors.append({"path": "brief.style", "message": f"normalizado de {style_raw!r} para {style!r}"})

    bpm = _as_int(data.get("bpm"), 120)
    if not (LIMITS["bpm"][0] <= bpm <= LIMITS["bpm"][1]):
        errors.append({"path": "brief.bpm", "message": f"{bpm} fora de {LIMITS['bpm']}; ajustado"})
        bpm = int(clamp(bpm, *LIMITS["bpm"]))

    beats_per_bar = _as_int(data.get("beats_per_bar"), 4)
    if not (LIMITS["beats_per_bar"][0] <= beats_per_bar <= LIMITS["beats_per_bar"][1]):
        errors.append(
            {"path": "brief.beats_per_bar", "message": f"{beats_per_bar} fora de 3..7; ajustado"}
        )
        beats_per_bar = int(clamp(beats_per_bar, *LIMITS["beats_per_bar"]))

    intro_bars = _as_int(data.get("intro_bars"), 2)
    if not (0 <= intro_bars <= 8):
        errors.append({"path": "brief.intro_bars", "message": f"{intro_bars} fora de 0..8; ajustado"})
        intro_bars = int(clamp(intro_bars, 0, 8))

    loop_type = str(data.get("loop_type") or "loop")
    if loop_type not in LOOP_TYPES:
        loop_type = "loop"
        errors.append({"path": "brief.loop_type", "message": "valor inválido; assumido 'loop'"})

    loop_bars = _as_int(data.get("loop_bars"), 8)
    loop_limits = (2, 8) if loop_type == "one_shot" else (4, 32)
    if not (loop_limits[0] <= loop_bars <= loop_limits[1]):
        errors.append(
            {
                "path": "brief.loop_bars",
                "message": f"{loop_bars} fora de {loop_limits[0]}..{loop_limits[1]}; ajustado",
            }
        )
        loop_bars = int(clamp(loop_bars, *loop_limits))

    root_pc = _as_int(data.get("root_midi_pc"), 0)
    if not (0 <= root_pc <= 11):
        errors.append({"path": "brief.root_midi_pc", "message": f"{root_pc} fora de 0..11; módulo 12"})
        root_pc %= 12

    mode = str(data.get("mode") or "major")
    if mode not in MODES:
        errors.append({"path": "brief.mode", "message": f"modo {mode!r} inválido; assumido 'major'"})
        mode = "major"

    chords = data.get("chord_progression") or []
    if not isinstance(chords, list) or not chords:
        errors.append({"path": "brief.chord_progression", "message": "vazio; usado ['I','V','vi','IV']"})
        chords = ["I", "V", "vi", "IV"]
    chords = [str(c) for c in chords][:16]
    if any(not c.strip() for c in chords):
        errors.append({"path": "brief.chord_progression", "message": "símbolo vazio removido"})
        chords = [c for c in chords if c.strip()] or ["I"]

    motif = data.get("leitmotif_intervals") or []
    if not isinstance(motif, list) or len(motif) < 2:
        errors.append({"path": "brief.leitmotif_intervals", "message": "curto; usado [0,4,7,12]"})
        motif = [0, 4, 7, 12]
    motif = [int(clamp(_as_int(i), -12, 12)) for i in motif][:12]

    notes_text = str(data.get("arrangement_notes") or "").strip()
    if not notes_text:
        errors.append({"path": "brief.arrangement_notes", "message": "vazio"})

    layers_raw = data.get("adaptive_layers") or []
    layers: list[str] = []
    if isinstance(layers_raw, list):
        for layer in layers_raw:
            key = str(layer).strip().lower()
            if key in LAYERS and key not in layers:
                layers.append(key)
    if is_layered(style) and not layers:
        layers = list(LAYERS)
        errors.append(
            {"path": "brief.adaptive_layers", "message": "estilo em camadas sem camadas; usado todas"}
        )
    if not is_layered(style) and layers:
        layers = []
        errors.append({"path": "brief.adaptive_layers", "message": "estilo 8-bit não usa camadas; limpo"})

    brief = MusicalBrief(
        title=title,
        style=style,
        bpm=bpm,
        beats_per_bar=beats_per_bar,
        intro_bars=intro_bars,
        loop_bars=loop_bars,
        root_midi_pc=root_pc,
        mode=mode,
        chord_progression=chords,
        leitmotif_intervals=motif,
        arrangement_notes=notes_text,
        loop_type=loop_type,
        adaptive_layers=layers,
    )
    return brief, errors


def validate_blueprint(data: dict[str, Any]) -> tuple[CompositionBlueprint, list[dict[str, str]]]:
    """Valida/normaliza um CompositionBlueprint completo.

    Erros estruturais (chaves em falta) lançam ``SchemaError``; problemas de
    valor são corrigidos com registo em ``warnings``.
    """
    if not isinstance(data, dict):
        raise SchemaError("blueprint não é um objeto JSON", [{"path": "$", "message": "esperado objeto"}])
    if "brief" not in data or "tracks" not in data:
        raise SchemaError(
            "blueprint incompleto: faltam 'brief' e/ou 'tracks'",
            [{"path": "$", "message": "esperado {brief, tracks}"}],
        )

    brief, warnings = validate_brief(data.get("brief") or {})
    tracks_raw = data.get("tracks") or []
    if not isinstance(tracks_raw, list) or not tracks_raw:
        raise SchemaError("blueprint sem pistas", [{"path": "tracks", "message": "lista vazia"}])

    profile = STYLE_PROFILE[brief.style]
    tracks: list[TrackScore] = []
    for idx, raw_track in enumerate(tracks_raw):
        if not isinstance(raw_track, dict):
            warnings.append({"path": f"tracks[{idx}]", "message": "não é objeto; ignorado"})
            continue
        track = TrackScore.from_dict(raw_track)
        base = f"tracks[{idx}]"
        if track.role not in ROLES:
            warnings.append({"path": f"{base}.role", "message": f"{track.role!r} inválido; 'lead'"})
            track.role = "lead"
        if track.layer not in LAYERS:
            warnings.append({"path": f"{base}.layer", "message": f"{track.layer!r} inválido; 'exploration'"})
            track.layer = "exploration"
        if not isinstance(track.gm_program, int) or not (0 <= track.gm_program <= 127):
            warnings.append({"path": f"{base}.gm_program", "message": "fora de 0..127; clamp"})
            track.gm_program = int(clamp(track.gm_program, 0, 127))
        if track.nes_duty not in profile["duties"]:
            if brief.style in ("nes_8bit", "gb_8bit"):
                warnings.append(
                    {"path": f"{base}.nes_duty", "message": f"{track.nes_duty} inválido; 0.25"}
                )
            track.nes_duty = 0.25
        if not (-1.0 <= track.pan <= 1.0):
            warnings.append({"path": f"{base}.pan", "message": "fora de -1..1; clamp"})
            track.pan = clamp(track.pan, -1.0, 1.0)

        clean_notes: list[NoteEvent] = []
        for j, note in enumerate(track.notes):
            if not (LIMITS["pitch"][0] <= note.pitch <= LIMITS["pitch"][1]):
                fixed = int(clamp(note.pitch, *LIMITS["pitch"]))
                warnings.append(
                    {"path": f"{base}.notes[{j}].pitch", "message": f"{note.pitch} -> {fixed}"}
                )
                note.pitch = fixed
            if note.start_beat < 0:
                warnings.append({"path": f"{base}.notes[{j}].start_beat", "message": "negativo -> 0"})
                note.start_beat = 0.0
            if note.duration_beats <= 0 or note.duration_beats > 64:
                warnings.append(
                    {
                        "path": f"{base}.notes[{j}].duration_beats",
                        "message": f"{note.duration_beats} inválido -> 0.25",
                    }
                )
                note.duration_beats = 0.25
            if not (1 <= note.velocity <= 127):
                note.velocity = int(clamp(note.velocity, 1, 127))
                warnings.append({"path": f"{base}.notes[{j}].velocity", "message": "clamp 1..127"})
            clean_notes.append(note)
        track.notes = sorted(clean_notes, key=lambda n: (n.start_beat, n.pitch))

        clean_chords: list[ChordBlock] = []
        for j, chord in enumerate(track.chords_for_arp):
            pitches = [p for p in chord.pitches if LIMITS["pitch"][0] <= p <= LIMITS["pitch"][1]]
            if len(pitches) < 2:
                warnings.append({"path": f"{base}.chords_for_arp[{j}]", "message": "menos de 2 notas; ignorado"})
                continue
            chord.pitches = sorted(pitches)[:4]
            chord.start_beat = max(0.0, chord.start_beat)
            chord.duration_beats = chord.duration_beats if chord.duration_beats > 0 else 1.0
            clean_chords.append(chord)
        track.chords_for_arp = sorted(clean_chords, key=lambda c: c.start_beat)
        tracks.append(track)

    return CompositionBlueprint(brief=brief, tracks=tracks), warnings


# ---------------------------------------------------------------------------
# Extração de JSON do conteúdo do LLM
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def parse_json_content(content: Any) -> dict[str, Any]:
    """Extrai o primeiro objeto JSON do conteúdo textual devolvido por um LLM."""
    if isinstance(content, dict):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
        content = "".join(parts)
    text = str(content or "").strip()
    if not text:
        raise SchemaError("conteúdo vazio do LLM")
    match = _FENCE_RE.search(text)
    if match:
        text = match.group(1).strip()
    try:
        value = json.loads(text)
        if isinstance(value, dict):
            return value
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    while start != -1:
        depth = 0
        in_string = False
        escape = False
        for pos in range(start, len(text)):
            char = text[pos]
            if in_string:
                if escape:
                    escape = False
                elif char == "\\":
                    escape = True
                elif char == '"':
                    in_string = False
                continue
            if char == '"':
                in_string = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start : pos + 1]
                    try:
                        value = json.loads(candidate)
                        if isinstance(value, dict):
                            return value
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise SchemaError("não foi possível extrair JSON válido do conteúdo", [{"path": "$", "message": text[:200]}])
