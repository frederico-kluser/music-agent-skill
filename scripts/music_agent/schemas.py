"""Contratos tipados (estilo Pydantic v2, sem dependências) da music-agent-skill.

Tudo o que atravessa a fronteira LLM -> código é validado aqui antes de virar
áudio. Há dois níveis deliberadamente separados:

* ``validate_brief`` / ``validate_blueprint`` — **normalizam** dados e devolvem
  a lista de ajustes aplicados (usados por ``validate --fix`` e por dados
  manuais legados);
* ``require_brief`` / ``require_blueprint`` — **verificam sem ajustar** e
  lançam ``SchemaError`` na primeira divergência (usados no pipeline, para que
  um resultado do LLM nunca seja "consertado" silenciosamente).

Métrica: ``beats_per_bar`` é o numerador e ``beat_unit`` o denominador (4 =
semínima). ``start_beat``/``duration_beats`` são medidos em semínimas e o BPM é
sempre semínimas por minuto. Os blueprints antigos, sem ``beat_unit``, assumem
4/4 e continuam válidos.
"""

from __future__ import annotations

import json
import math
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

#: Intervalos (semitons) de cada modo, a partir da tônica.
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

BEAT_UNITS: tuple[int, ...] = (2, 4, 8, 16)

#: Prioridade usada quando é preciso cortar vozes/tracks para respeitar o chip.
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
    "percussion": (35, 72),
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

DRUM_PRIORITY: dict[int, int] = {
    35: 100,
    36: 100,
    38: 90,
    40: 90,
    37: 70,
    39: 70,
    41: 60,
    43: 60,
    45: 60,
    47: 60,
    48: 60,
    50: 60,
    49: 50,
    51: 45,
    52: 40,
    53: 40,
    55: 35,
    57: 35,
    59: 35,
    42: 20,
    44: 20,
    46: 25,
}
#: 1 = bumbo/caixa, 2 = tom, 3 = prato/chimbal, 4 = percussão avulsa.
DRUM_FAMILY: dict[int, int] = {
    **{note: 1 for note in (35, 36, 37, 38, 39, 40)},
    **{note: 2 for note in (41, 43, 45, 47, 48, 50)},
    **{note: 3 for note in (42, 44, 46, 49, 51, 52, 53, 55, 57, 59)},
    **{note: 4 for note in (54, 56, 58)},
}

#: Perfil de hardware por estilo. Fonte única para compositor, validadores,
#: sintetizador e documentação de importação.
STYLE_PROFILE: dict[str, dict[str, Any]] = {
    "nes_8bit": {
        "label": "NES / Famicom — Ricoh 2A03 (8-bit)",
        "chip": "Ricoh 2A03 APU",
        "max_tracks": 4,
        "max_voices": 4,
        "monophonic": True,
        "hard_pan": False,
        "mono_output": True,
        "reverb": False,
        "lowpass_hz": 14000,
        "bpm_range": (60, 190),
        "duties": (0.125, 0.25, 0.5),
        "roles": ("lead", "harmony_arp", "bass", "drums"),
        "channel_map": ("pulse1", "pulse2", "triangle", "noise"),
        "layer_mode": "single",
        "pitch_range": {"lead": (45, 96), "harmony_arp": (43, 96), "bass": (36, 60)},
        "melodic_roles": ("lead", "harmony_arp"),
    },
    "gb_8bit": {
        "label": "Game Boy DMG-01 (8-bit portátil)",
        "chip": "Sharp LR35902 APU",
        "max_tracks": 4,
        "max_voices": 4,
        "monophonic": True,
        "hard_pan": True,
        "mono_output": False,
        "reverb": False,
        "lowpass_hz": 12000,
        "bpm_range": (60, 185),
        "duties": (0.125, 0.25, 0.5),
        "roles": ("lead", "harmony_arp", "bass", "drums"),
        "channel_map": ("pulse1", "pulse2", "wave", "noise"),
        "layer_mode": "single",
        "pitch_range": {"lead": (45, 96), "harmony_arp": (43, 96), "bass": (36, 60)},
        "melodic_roles": ("lead", "harmony_arp"),
    },
    "genesis_16bit": {
        "label": "Mega Drive / Genesis — YM2612 + SN76489 (16-bit FM)",
        "chip": "Yamaha YM2612 (6 canais FM; DAC ocupa o FM6) + PSG SN76489",
        "max_tracks": 6,
        "max_voices": 6,
        "monophonic": True,
        "hard_pan": False,
        "mono_output": False,
        "reverb": False,
        "lowpass_hz": 16000,
        "bpm_range": (80, 200),
        "duties": (0.125, 0.25, 0.5),
        "roles": ("lead", "bass", "harmony_arp", "pad", "counter", "drums"),
        "channel_map": ("fm1", "fm2", "fm3", "fm4", "fm5", "dac"),
        "layer_mode": "layered",
        "pitch_range": {"bass": (28, 58)},
        "melodic_roles": ("lead", "harmony_arp", "counter", "pad"),
        "dac_channel": True,
    },
    "snes_16bit": {
        "label": "Super Nintendo — SPC700 + S-DSP (16-bit por amostras)",
        "chip": "Sony SPC700 + S-DSP (8 vozes, BRR 32 kHz; aqui DSP aproximado)",
        "max_tracks": 8,
        "max_voices": 8,
        "monophonic": False,
        "hard_pan": False,
        "mono_output": False,
        "reverb": True,
        "lowpass_hz": 11000,
        "bpm_range": (70, 175),
        "duties": (0.125, 0.25, 0.5),
        "roles": ("lead", "harmony_arp", "bass", "pad", "counter", "strings", "drums", "percussion"),
        "channel_map": tuple(f"v{index}" for index in range(1, 9)),
        "layer_mode": "layered",
        "pitch_range": {"bass": (28, 60)},
        "melodic_roles": ("lead", "harmony_arp", "counter", "pad", "strings"),
    },
    "orchestral_theme": {
        "label": "Tema orquestral / trilha moderna (SoundFont ou DSP)",
        "chip": "Síntese por amostras / orquestra virtual (aproximação)",
        "max_tracks": 12,
        "max_voices": 16,
        "monophonic": False,
        "hard_pan": False,
        "mono_output": False,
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
        "channel_map": tuple(f"v{index}" for index in range(1, 17)),
        "layer_mode": "layered",
        "pitch_range": {},
        "melodic_roles": ("lead", "harmony_arp", "counter", "pad", "strings"),
    },
}

DEFAULT_GM: dict[str, int] = {
    "lead": 73,
    "harmony_arp": 46,
    "bass": 33,
    "pad": 52,
    "counter": 60,
    "strings": 48,
    "drums": 0,
    "percussion": 47,
}

DEFAULT_GM_GENESIS: dict[str, int] = {
    "bass": 36,
    "lead": 81,
    "harmony_arp": 14,
    "pad": 89,
    "counter": 62,
    "drums": 0,
    "percussion": 0,
}

SR_DEFAULT = 44100
TPQ_DEFAULT = 480

#: Limites usados na validação dura.
LIMITS: dict[str, tuple[float, float]] = {
    "bpm": (60, 200),
    "beats_per_bar": (2, 12),
    "intro_bars": (0, 8),
    "loop_bars": (1, 64),
    "one_shot_bars": (1, 32),
    "root_midi_pc": (0, 11),
    "pitch": (24, 108),
    "velocity": (1, 127),
    "gm_program": (0, 127),
    "duration_beats": (0.0, 64.0),
    "arp_step_beats": (0.03125, 2.0),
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

SCHEMA_VERSION = 2

#: Versões progressivas de arpejo aceitas (semínimas por passo).
ARP_STEPS: tuple[float, ...] = (0.03125, 0.0625, 0.125, 0.25, 0.5, 1.0)

#: Ordem de fallback de papéis quando o estilo não tem o papel pedido.
ROLE_SUBSTITUTES: dict[str, tuple[str, ...]] = {
    "counter": ("harmony_arp", "lead"),
    "strings": ("pad", "harmony_arp"),
    "pad": ("harmony_arp",),
    "percussion": ("drums",),
}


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


def normalize_style(style: str, default: str = "nes_8bit") -> str:
    key = (style or "").strip().lower()
    if key in STYLES:
        return key
    if key in STYLE_ALIASES:
        return STYLE_ALIASES[key]
    normalized = re.sub(r"[\s\-]+", "_", key)
    if normalized in STYLE_ALIASES:
        return STYLE_ALIASES[normalized]
    return STYLE_ALIASES.get(key.replace(" ", ""), default)


def is_layered(style: str) -> bool:
    return STYLE_PROFILE[normalize_style(style)]["layer_mode"] == "layered"


def mode_intervals(mode: str) -> tuple[int, ...]:
    return MODES.get(mode, MODES["major"])


def mode_degree_count(mode: str) -> int:
    return len(mode_intervals(mode))


def supports_degree(mode: str, degree: int) -> bool:
    return 1 <= int(degree) <= mode_degree_count(mode)


def quarter_beats_per_bar(brief: "MusicalBrief") -> float:
    unit = int(getattr(brief, "beat_unit", 4) or 4)
    return float(brief.beats_per_bar) * 4.0 / float(unit)


def total_beats(brief: "MusicalBrief") -> float:
    """Total em **semínimas** (unidade de start_beat/duration_beats)."""
    return float(brief.intro_bars + brief.loop_bars) * quarter_beats_per_bar(brief)


def loop_start_beat(brief: "MusicalBrief") -> float:
    return float(brief.intro_bars) * quarter_beats_per_bar(brief)


def bars_to_beats(brief: "MusicalBrief", bars: float) -> float:
    return float(bars) * quarter_beats_per_bar(brief)


def beats_to_bars(brief: "MusicalBrief", beats: float) -> float:
    return float(beats) / quarter_beats_per_bar(brief)


def mode_defaults(style: str) -> dict[str, Any]:
    style = normalize_style(style)
    layered = is_layered(style)
    return {
        "beats_per_bar": 4,
        "beat_unit": 4,
        "intro_bars": 2,
        "loop_bars": 16 if layered else 8,
        "loop_type": "loop",
        "adaptive_layers": list(LAYERS) if layered else [],
        "chord_progression": default_progression(style),
        "leitmotif_intervals": [0, 4, 7, 12],
    }


def default_progression(style: str) -> list[str]:
    if normalize_style(style) in ("nes_8bit", "gb_8bit"):
        return ["i", "VI", "III", "VII"] if normalize_style(style) == "nes_8bit" else ["i", "iv", "i", "VII"]
    return ["i", "VI", "III", "VII"]


#: Progressões padrão em **graus relativos à escala do modo**. Acidentes
#: alteram o grau (ex.: ``bII`` em frígio é o Dó bequadro já contido no modo?
#: não: o modo frígio já tem 1 semitom, por isso o preset usa ``II``).
MODE_PROGRESSIONS: dict[str, list[str]] = {
    "major": ["I", "V", "vi", "IV"],
    "minor": ["i", "VI", "III", "VII"],
    "dorian": ["i", "IV", "VII", "i"],
    "phrygian": ["i", "II", "i", "VII"],
    "lydian": ["I", "II", "vi", "IV"],
    "mixolydian": ["I", "VII", "IV", "I"],
    "harmonic_minor": ["i", "V", "i", "iv"],
    "phrygian_dominant": ["i", "II", "VII", "i"],
    "locrian": ["i", "V", "II", "i"],
    "pentatonic_minor": ["i", "iv", "i", "v"],
}


# ---------------------------------------------------------------------------
# Cifras: grau relativo à escala do modo, com acidentes e extensões
# ---------------------------------------------------------------------------

_ROMAN_DEGREES = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7}
_CHORD_RE = re.compile(
    r"^([#b]?)([ivIV]+)(°|ø|\+|o|sus2|sus4|maj7|m7|7|6|add9|9|11|13)?$"
)

_CHORD_QUALITY: dict[str, str] = {
    "": "triad",
    "°": "diminished",
    "o": "diminished",
    "ø": "half_diminished",
    "+": "augmented",
    "sus2": "sus2",
    "sus4": "sus4",
    "maj7": "maj7",
    "m7": "min7",
    "7": "dominant7",
    "6": "major6",
    "add9": "add9",
    "9": "dominant9",
    "11": "dominant11",
    "13": "dominant13",
}


def parse_chord_symbol(symbol: str) -> dict[str, Any] | None:
    """Interpreta cifra romana (``i``, ``bVII``, ``V7``, ``iv°``...)."""
    match = _CHORD_RE.match((symbol or "").strip())
    if not match:
        return None
    accidental, roman, suffix = match.groups()
    degree = _ROMAN_DEGREES.get(roman.lower())
    if degree is None:
        return None
    quality = "minor" if roman.islower() else "major"
    if suffix == "°" or suffix == "o":
        quality = "diminished"
    elif suffix == "ø":
        quality = "half_diminished"
    elif suffix == "+":
        quality = "augmented"
    extension = _CHORD_QUALITY.get(suffix or "", "triad")
    return {
        "degree": degree,
        "accidental": 1 if accidental == "#" else (-1 if accidental == "b" else 0),
        "quality": quality,
        "extension": extension,
        "suffix": suffix or "",
        "roman": roman,
    }


def chord_supported(symbol: str, mode: str) -> bool:
    parsed = parse_chord_symbol(symbol)
    return bool(parsed) and supports_degree(mode, parsed["degree"])


def chord_root_pc(symbol: str, root_pc: int, mode: str) -> int | None:
    """Classe de altura da fundamental: grau da escala + acidente."""
    parsed = parse_chord_symbol(symbol)
    if parsed is None or not supports_degree(mode, parsed["degree"]):
        return None
    intervals = mode_intervals(mode)
    semitone = intervals[(parsed["degree"] - 1) % len(intervals)] + parsed["accidental"]
    return (root_pc + semitone) % 12


def chord_tone_pcs(symbol: str, root_pc: int, mode: str) -> set[int]:
    """Classes de altura da tríade/extensão, resolvidas por função."""
    root = chord_root_pc(symbol, root_pc, mode)
    if root is None:
        return set()
    parsed = parse_chord_symbol(symbol) or {}
    quality = parsed.get("quality", "major")
    extension = parsed.get("extension", "triad")
    if not parsed.get("suffix"):
        # Sem sufixo, a qualidade é a diatônica do grau na escala do modo.
        quality, diatonic_third, diatonic_fifth = _diatonic_triad(mode, int(parsed.get("degree", 1)))
        if extension == "triad":
            return {
                root,
                (root + diatonic_third) % 12,
                (root + diatonic_fifth) % 12,
            }
    third = 3 if quality in ("minor", "min7") else 4
    if quality == "diminished":
        third = 3
    if quality == "half_diminished":
        third = 3
    fifth = 6 if quality in ("diminished",) else (8 if quality == "augmented" else 7)
    if extension == "sus2":
        tones = [root, (root + 2) % 12, (root + 7) % 12]
    elif extension == "sus4":
        tones = [root, (root + 5) % 12, (root + 7) % 12]
    else:
        tones = [root, (root + third) % 12, (root + fifth) % 12]
    if extension in ("maj7", "min7", "dominant7", "9", "11", "13"):
        seventh = 11 if extension == "maj7" else 10
        tones.append((root + seventh) % 12)
    if extension in ("9", "add9"):
        tones.append((root + 2) % 12)
    if extension == "6":
        tones.append((root + 9) % 12)
    return set(tones)


def _diatonic_triad(mode: str, degree: int) -> tuple[str, int, int]:
    """Terça/quinta diatônicas de um grau, com qualidade de tríade."""
    intervals = mode_intervals(mode)
    size = len(intervals)
    index = (int(degree) - 1) % size
    octave = (int(degree) - 1) // size
    root_interval = intervals[index] + 12 * octave
    third_index = (index + 2) % size
    third_octave = (index + 2) // size
    fifth_index = (index + 4) % size
    fifth_octave = (index + 4) // size
    third = intervals[third_index] + 12 * third_octave - root_interval
    fifth = intervals[fifth_index] + 12 * fifth_octave - root_interval
    third %= 12
    fifth %= 12
    if third == 3:
        quality = "diminished" if fifth == 6 else "minor"
    elif third == 4:
        quality = "augmented" if fifth == 8 else "major"
    elif third == 5:
        quality = "sus4"
    elif third == 2:
        quality = "sus2"
    else:
        quality = "major"
    return quality, third, fifth


def chord_label(symbol: str, root_pc: int, mode: str) -> str:
    root = chord_root_pc(symbol, root_pc, mode)
    if root is None:
        return symbol
    return f"{NOTE_NAMES[root % 12]}{'m' if (parse_chord_symbol(symbol) or {}).get('quality') == 'minor' else ''}"


# ---------------------------------------------------------------------------
# Modelos
# ---------------------------------------------------------------------------


def _finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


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
    arp_step_beats: float = 0.125

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "role": self.role,
            "layer": self.layer,
            "gm_program": int(self.gm_program),
            "nes_duty": float(self.nes_duty),
            "pan": round(float(self.pan), 4),
            "notes": [note.to_dict() for note in self.notes],
            "chords_for_arp": [chord.to_dict() for chord in self.chords_for_arp],
            "arp_step_beats": float(self.arp_step_beats),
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
            notes=[NoteEvent.from_dict(item) for item in data.get("notes", []) or []],
            chords_for_arp=[ChordBlock.from_dict(item) for item in data.get("chords_for_arp", []) or []],
            arp_step_beats=float(data.get("arp_step_beats", 0.125)),
        )


@dataclass
class MusicalBrief:
    title: str
    style: str
    bpm: int
    beats_per_bar: int = 4
    beat_unit: int = 4
    intro_bars: int = 2
    loop_bars: int = 8
    root_midi_pc: int = 0
    mode: str = "major"
    chord_progression: list[str] = field(default_factory=lambda: ["I", "V", "vi", "IV"])
    leitmotif_intervals: list[int] = field(default_factory=lambda: [0, 4, 7, 12])
    arrangement_notes: str = ""
    loop_type: str = "loop"
    adaptive_layers: list[str] = field(default_factory=list)

    @property
    def quarter_beats_per_bar(self) -> float:
        return quarter_beats_per_bar(self)

    @property
    def measure(self) -> str:
        return f"{self.beats_per_bar}/{self.beat_unit}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "style": self.style,
            "bpm": int(self.bpm),
            "beats_per_bar": int(self.beats_per_bar),
            "beat_unit": int(self.beat_unit),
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
            beat_unit=int(data.get("beat_unit", 4) or 4),
            intro_bars=int(data.get("intro_bars", 2)),
            loop_bars=int(data.get("loop_bars", 8)),
            root_midi_pc=int(data.get("root_midi_pc", 0)),
            mode=str(data.get("mode") or "major"),
            chord_progression=[str(item) for item in data.get("chord_progression") or ["I", "V", "vi", "IV"]],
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
        return {"brief": self.brief.to_dict(), "tracks": [track.to_dict() for track in self.tracks]}

    def model_dump_json(self, **kwargs: Any) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, **kwargs)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CompositionBlueprint":
        return cls(
            brief=MusicalBrief.from_dict(data.get("brief") or {}),
            tracks=[TrackScore.from_dict(item) for item in (data.get("tracks") or [])],
        )

    def notes_by_beat(self) -> float:
        return sum(len(track.notes) for track in self.tracks)


@dataclass
class AudioCritique:
    approved: bool
    score_1_to_10: int
    melody_feedback: str
    harmony_and_chip_feedback: str
    rhythm_and_loop_feedback: str
    actionable_fixes: list[str] = field(default_factory=list)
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
        return cls(
            approved=bool(data.get("approved", False)),
            score_1_to_10=int(data.get("score_1_to_10", 1)),
            melody_feedback=str(data.get("melody_feedback") or ""),
            harmony_and_chip_feedback=str(data.get("harmony_and_chip_feedback") or ""),
            rhythm_and_loop_feedback=str(data.get("rhythm_and_loop_feedback") or ""),
            actionable_fixes=[str(item) for item in (data.get("actionable_fixes") or [])],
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
        "arp_step_beats": {"type": "number", "enum": [0.0625, 0.125, 0.25, 0.5]},
    }
)

BRIEF_SCHEMA: dict[str, Any] = _obj(
    {
        "title": {"type": "string"},
        "style": {"type": "string", "enum": list(STYLES)},
        "bpm": {"type": "integer"},
        "beats_per_bar": {"type": "integer"},
        "beat_unit": {"type": "integer", "enum": list(BEAT_UNITS)},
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
# Validação / normalização do Brief
# ---------------------------------------------------------------------------


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def _issue(path: str, message: str, code: str = "schema") -> dict[str, str]:
    return {"path": path, "message": message, "code": code}


def _require_key(data: dict[str, Any], key: str, errors: list[dict[str, str]]) -> bool:
    if key not in data:
        errors.append(_issue(f"brief.{key}", "campo obrigatório ausente", "missing_field"))
        return False
    return True


def _int_field(
    data: dict[str, Any],
    key: str,
    *,
    errors: list[dict[str, str]],
    adjustments: list[dict[str, str]],
    default: int,
    low: int,
    high: int,
    repair: bool,
    strict_required: bool = True,
) -> int:
    path = f"brief.{key}"
    if key not in data:
        if strict_required:
            errors.append(_issue(path, "campo obrigatório ausente", "missing_field"))
        adjustments.append(_issue(path, f"ausente; usado {default}", "default"))
        return int(default)
    value = data[key]
    if not _finite_number(value) or float(value) != int(float(value)):
        errors.append(_issue(path, f"esperado inteiro finito, recebido {value!r}", "type"))
        return int(default)
    number = int(float(value))
    if not (low <= number <= high):
        errors.append(_issue(path, f"{number} fora de {low}..{high}", "range"))
        if repair:
            fixed = int(clamp(number, low, high))
            adjustments.append(_issue(path, f"{number} -> {fixed}", "clamped"))
            return fixed
        return number
    return number


def validate_brief(
    data: dict[str, Any], *, repair: bool = True
) -> tuple[MusicalBrief, list[dict[str, str]]]:
    """Normaliza e valida um brief.

    Em ``repair=True`` (predefinição) valores fora de faixa são ajustados e
    devolvidos na lista de ajustes. Em ``repair=False`` a função é estrita:
    qualquer divergência lança ``SchemaError`` com todos os problemas.
    """
    if not isinstance(data, dict):
        raise SchemaError("brief não é um objeto JSON", [_issue("$", "esperado objeto", "type")])
    errors: list[dict[str, str]] = []
    adjustments: list[dict[str, str]] = []

    title_raw = data.get("title")
    if not isinstance(title_raw, str) or not title_raw.strip():
        errors.append(_issue("brief.title", "título obrigatório (texto não vazio)", "missing_field"))
        title = "Tema sem título"
    else:
        title = title_raw.strip()[:120]

    style_raw = data.get("style")
    if not isinstance(style_raw, str) or normalize_style(style_raw, default="") not in STYLES:
        errors.append(_issue("brief.style", f"estilo inválido: {style_raw!r}", "enum"))
        style = "nes_8bit"
    else:
        style = normalize_style(style_raw)
        if style_raw.lower() not in STYLES and style_raw.lower() not in STYLE_ALIASES:
            adjustments.append(_issue("brief.style", f"{style_raw!r} -> {style!r}", "normalized"))

    bpm = _int_field(
        data, "bpm", errors=errors, adjustments=adjustments, default=120,
        low=int(LIMITS["bpm"][0]), high=int(LIMITS["bpm"][1]), repair=repair,
    )
    beats_per_bar = _int_field(
        data, "beats_per_bar", errors=errors, adjustments=adjustments, default=4,
        low=int(LIMITS["beats_per_bar"][0]), high=int(LIMITS["beats_per_bar"][1]), repair=repair,
    )
    beat_unit = _int_field(
        data, "beat_unit", errors=errors, adjustments=adjustments, default=4,
        low=2, high=16, repair=repair, strict_required=False,
    )
    if beat_unit not in BEAT_UNITS:
        errors.append(_issue("brief.beat_unit", f"denominador inválido: {beat_unit}; use 2, 4, 8 ou 16", "enum"))
        if repair:
            beat_unit = min(BEAT_UNITS, key=lambda unit: abs(unit - beat_unit))
            adjustments.append(_issue("brief.beat_unit", f"ajustado para {beat_unit}", "normalized"))
    intro_bars = _int_field(
        data, "intro_bars", errors=errors, adjustments=adjustments, default=2,
        low=0, high=int(LIMITS["intro_bars"][1]), repair=repair,
    )

    loop_type_raw = data.get("loop_type", "loop")
    if loop_type_raw not in LOOP_TYPES:
        errors.append(_issue("brief.loop_type", f"inválido: {loop_type_raw!r}", "enum"))
        loop_type = "loop"
    else:
        loop_type = str(loop_type_raw)

    loop_low, loop_high = (
        (int(LIMITS["one_shot_bars"][0]), int(LIMITS["one_shot_bars"][1]))
        if loop_type == "one_shot"
        else (4, int(LIMITS["loop_bars"][1]))
    )
    loop_bars = _int_field(
        data, "loop_bars", errors=errors, adjustments=adjustments, default=4 if loop_type == "one_shot" else 8,
        low=loop_low, high=loop_high, repair=repair,
    )
    if loop_type == "one_shot" and intro_bars + loop_bars > int(LIMITS["one_shot_bars"][1]):
        errors.append(
            _issue(
                "brief.loop_bars",
                f"one-shot com {intro_bars + loop_bars} compassos; máximo {LIMITS['one_shot_bars'][1]}",
                "range",
            )
        )
        if repair:
            loop_bars = max(1, int(LIMITS["one_shot_bars"][1]) - intro_bars)
            adjustments.append(_issue("brief.loop_bars", f"reduzido para {loop_bars}", "clamped"))

    root_pc = _int_field(
        data, "root_midi_pc", errors=errors, adjustments=adjustments, default=0,
        low=0, high=11, repair=repair,
    )

    mode_raw = data.get("mode", "major")
    if "mode" not in data:
        errors.append(_issue("brief.mode", "campo obrigatório ausente", "missing_field"))
    if not isinstance(mode_raw, str) or mode_raw not in MODES:
        errors.append(_issue("brief.mode", f"modo inválido: {mode_raw!r}", "enum"))
        mode = "major"
    else:
        mode = mode_raw

    chords_raw = data.get("chord_progression")
    chords: list[str] = []
    if not isinstance(chords_raw, list) or not chords_raw:
        errors.append(_issue("brief.chord_progression", "lista de cifras obrigatória", "missing_field"))
        chords = list(MODE_PROGRESSIONS[mode])
        adjustments.append(_issue("brief.chord_progression", f"usada progressão padrão {chords}", "default"))
    else:
        for index, symbol in enumerate(chords_raw[:16]):
            if not isinstance(symbol, str) or not parse_chord_symbol(symbol):
                errors.append(_issue(f"brief.chord_progression[{index}]", f"cifra inválida: {symbol!r}", "value"))
                continue
            if not chord_supported(symbol, mode):
                errors.append(
                    _issue(
                        f"brief.chord_progression[{index}]",
                        f"grau não existe em {mode} ({mode_degree_count(mode)} graus): {symbol!r}",
                        "unsupported",
                    )
                )
                continue
            chords.append(symbol)
        if not chords:
            chords = list(MODE_PROGRESSIONS[mode])
            adjustments.append(_issue("brief.chord_progression", "cifras inválidas substituídas", "default"))

    motif_raw = data.get("leitmotif_intervals")
    motif: list[int] = []
    if not isinstance(motif_raw, list) or len(motif_raw) < 2:
        errors.append(_issue("brief.leitmotif_intervals", "mínimo de 2 intervalos", "missing_field"))
        motif = [0, 4, 7, 12]
        adjustments.append(_issue("brief.leitmotif_intervals", "motivo padrão usado", "default"))
    else:
        for index, value in enumerate(motif_raw[:12]):
            if not _finite_number(value) or float(value) != int(float(value)):
                errors.append(_issue(f"brief.leitmotif_intervals[{index}]", "esperado inteiro", "type"))
                continue
            number = int(float(value))
            if not (-12 <= number <= 12):
                errors.append(_issue(f"brief.leitmotif_intervals[{index}]", f"{number} fora de -12..12", "range"))
                if repair:
                    number = int(clamp(number, -12, 12))
                    adjustments.append(_issue(f"brief.leitmotif_intervals[{index}]", "clamp", "clamped"))
            motif.append(number)
        if len(motif) < 2:
            motif = [0, 4, 7, 12]

    notes_text = data.get("arrangement_notes")
    if not isinstance(notes_text, str) or not notes_text.strip():
        errors.append(_issue("brief.arrangement_notes", "notas de arranjo obrigatórias", "missing_field"))
        notes_text = ""
    else:
        notes_text = notes_text.strip()

    layers_raw = data.get("adaptive_layers", [])
    layers: list[str] = []
    if not isinstance(layers_raw, list):
        errors.append(_issue("brief.adaptive_layers", "esperada lista", "type"))
    else:
        for index, value in enumerate(layers_raw):
            if not isinstance(value, str) or value not in LAYERS:
                errors.append(_issue(f"brief.adaptive_layers[{index}]", f"camada inválida: {value!r}", "enum"))
            elif value not in layers:
                layers.append(value)
    if is_layered(style):
        if not layers:
            errors.append(_issue("brief.adaptive_layers", "estilo em camadas exige camadas", "missing_field"))
            layers = list(LAYERS)
            adjustments.append(_issue("brief.adaptive_layers", "todas as camadas usadas", "default"))
    elif layers:
        errors.append(_issue("brief.adaptive_layers", "estilo 8-bit não usa camadas", "value"))
        layers = []
        adjustments.append(_issue("brief.adaptive_layers", "camadas removidas", "normalized"))

    brief = MusicalBrief(
        title=title,
        style=style,
        bpm=bpm,
        beats_per_bar=beats_per_bar,
        beat_unit=beat_unit,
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
    if errors and not repair:
        raise SchemaError("brief inválido", errors)
    return brief, adjustments


def require_brief(data: dict[str, Any]) -> MusicalBrief:
    """Validação estrita (sem ajustes) usada no pipeline."""
    brief, _ = validate_brief(data, repair=False)
    return brief


# ---------------------------------------------------------------------------
# Validação / normalização do Blueprint
# ---------------------------------------------------------------------------


def _strict_field(
    data: dict[str, Any],
    key: str,
    path: str,
    expected: type | tuple[type, ...],
    errors: list[dict[str, str]],
) -> Any:
    if key not in data:
        errors.append(_issue(path, "campo obrigatório ausente", "missing_field"))
        return None
    value = data[key]
    if expected is float:
        if not _finite_number(value):
            errors.append(_issue(path, f"esperado número finito, recebido {value!r}", "type"))
            return None
        return float(value)
    if expected is int:
        if not _finite_number(value) or float(value) != int(float(value)):
            errors.append(_issue(path, f"esperado inteiro, recebido {value!r}", "type"))
            return None
        return int(float(value))
    if not isinstance(value, expected) or isinstance(value, bool) and bool not in expected:
        errors.append(_issue(path, f"esperado {expected}, recebido {type(value).__name__}", "type"))
        return None
    return value


def _validate_track_strict(track: dict[str, Any], path: str, errors: list[dict[str, str]]) -> None:
    name = _strict_field(track, "name", f"{path}.name", str, errors)
    if isinstance(name, str) and not name.strip():
        errors.append(_issue(f"{path}.name", "nome vazio", "value"))
    role = _strict_field(track, "role", f"{path}.role", str, errors)
    if isinstance(role, str) and role not in ROLES:
        errors.append(_issue(f"{path}.role", f"papel inválido: {role!r}", "enum"))
    layer = _strict_field(track, "layer", f"{path}.layer", str, errors)
    if isinstance(layer, str) and layer not in LAYERS:
        errors.append(_issue(f"{path}.layer", f"camada inválida: {layer!r}", "enum"))
    gm = _strict_field(track, "gm_program", f"{path}.gm_program", int, errors)
    if gm is not None and not 0 <= gm <= 127:
        errors.append(_issue(f"{path}.gm_program", "fora de 0..127", "range"))
    duty = _strict_field(track, "nes_duty", f"{path}.nes_duty", float, errors)
    if duty is not None and duty not in (0.125, 0.25, 0.5):
        errors.append(_issue(f"{path}.nes_duty", "use 0.125, 0.25 ou 0.5", "enum"))
    pan = _strict_field(track, "pan", f"{path}.pan", float, errors)
    if pan is not None and not -1.0 <= pan <= 1.0:
        errors.append(_issue(f"{path}.pan", "fora de -1..1", "range"))
    # Campo aditivo (schema v2): ausente em blueprints antigos -> 0.125 (fusa).
    if "arp_step_beats" in track:
        step = _strict_field(track, "arp_step_beats", f"{path}.arp_step_beats", float, errors)
        if step is not None and not (LIMITS["arp_step_beats"][0] <= step <= LIMITS["arp_step_beats"][1]):
            errors.append(_issue(f"{path}.arp_step_beats", "passo de arpejo fora de 0.03125..2", "range"))
    notes = _strict_field(track, "notes", f"{path}.notes", list, errors)
    if isinstance(notes, list):
        for index, note in enumerate(notes):
            note_path = f"{path}.notes[{index}]"
            if not isinstance(note, dict):
                errors.append(_issue(note_path, "esperado objeto", "type"))
                continue
            pitch = _strict_field(note, "pitch", f"{note_path}.pitch", int, errors)
            if pitch is not None and not 24 <= pitch <= 108:
                errors.append(_issue(f"{note_path}.pitch", "fora de 24..108", "range"))
            start = _strict_field(note, "start_beat", f"{note_path}.start_beat", float, errors)
            if start is not None and start < 0:
                errors.append(_issue(f"{note_path}.start_beat", "negativo", "range"))
            duration = _strict_field(note, "duration_beats", f"{note_path}.duration_beats", float, errors)
            if duration is not None and not 0 < duration <= 64:
                errors.append(_issue(f"{note_path}.duration_beats", "fora de 0..64", "range"))
            velocity = _strict_field(note, "velocity", f"{note_path}.velocity", int, errors)
            if velocity is not None and not 1 <= velocity <= 127:
                errors.append(_issue(f"{note_path}.velocity", "fora de 1..127", "range"))
    chords = _strict_field(track, "chords_for_arp", f"{path}.chords_for_arp", list, errors)
    if isinstance(chords, list):
        for index, chord in enumerate(chords):
            chord_path = f"{path}.chords_for_arp[{index}]"
            if not isinstance(chord, dict):
                errors.append(_issue(chord_path, "esperado objeto", "type"))
                continue
            pitches = _strict_field(chord, "pitches", f"{chord_path}.pitches", list, errors)
            if isinstance(pitches, list):
                if not 2 <= len(pitches) <= 4:
                    errors.append(_issue(f"{chord_path}.pitches", "use 2 a 4 notas", "range"))
                for pitch_index, pitch in enumerate(pitches):
                    if not _finite_number(pitch) or float(pitch) != int(float(pitch)):
                        errors.append(_issue(f"{chord_path}.pitches[{pitch_index}]", "esperado inteiro", "type"))
                    elif not 24 <= int(pitch) <= 108:
                        errors.append(_issue(f"{chord_path}.pitches[{pitch_index}]", "fora de 24..108", "range"))
            start = _strict_field(chord, "start_beat", f"{chord_path}.start_beat", float, errors)
            if start is not None and start < 0:
                errors.append(_issue(f"{chord_path}.start_beat", "negativo", "range"))
            duration = _strict_field(chord, "duration_beats", f"{chord_path}.duration_beats", float, errors)
            if duration is not None and duration <= 0:
                errors.append(_issue(f"{chord_path}.duration_beats", "deve ser > 0", "range"))


def validate_blueprint(
    data: dict[str, Any], *, repair: bool = True
) -> tuple[CompositionBlueprint, list[dict[str, str]]]:
    """Normaliza/valida um blueprint completo.

    ``repair=True`` ajusta valores recuperáveis e devolve os ajustes;
    ``repair=False`` é estrito e lança ``SchemaError`` (sem inventar dados).
    """
    if not isinstance(data, dict):
        raise SchemaError("blueprint não é um objeto JSON", [_issue("$", "esperado objeto", "type")])
    if "brief" not in data or "tracks" not in data:
        raise SchemaError(
            "blueprint incompleto: faltam 'brief' e/ou 'tracks'",
            [_issue("$", "esperado {brief, tracks}", "missing_field")],
        )
    if not isinstance(data.get("brief"), dict):
        raise SchemaError("brief não é um objeto", [_issue("brief", "esperado objeto", "type")])

    brief, brief_adjustments = validate_brief(data.get("brief") or {}, repair=repair)
    tracks_raw = data.get("tracks")
    if not isinstance(tracks_raw, list) or not tracks_raw:
        raise SchemaError("blueprint sem pistas", [_issue("tracks", "lista não vazia obrigatória", "missing_field")])

    if repair:
        tracks: list[TrackScore] = []
        adjustments = list(brief_adjustments)
        for index, raw_track in enumerate(tracks_raw):
            if not isinstance(raw_track, dict):
                adjustments.append(_issue(f"tracks[{index}]", "não é objeto; ignorado", "ignored"))
                continue
            try:
                track = TrackScore.from_dict(raw_track)
            except (TypeError, ValueError) as exc:
                adjustments.append(_issue(f"tracks[{index}]", f"valores inválidos: {exc}", "coerced"))
                continue
            base = f"tracks[{index}]"
            if track.role not in ROLES:
                adjustments.append(_issue(f"{base}.role", f"{track.role!r} -> lead", "normalized"))
                track.role = "lead"
            if track.layer not in LAYERS:
                adjustments.append(_issue(f"{base}.layer", f"{track.layer!r} -> exploration", "normalized"))
                track.layer = "exploration"
            track.gm_program = int(clamp(track.gm_program, 0, 127))
            if track.nes_duty not in (0.125, 0.25, 0.5):
                adjustments.append(_issue(f"{base}.nes_duty", "-> 0.25", "normalized"))
                track.nes_duty = 0.25
            track.pan = float(clamp(track.pan, -1.0, 1.0))
            track.arp_step_beats = float(
                clamp(track.arp_step_beats, *LIMITS["arp_step_beats"])
            )
            notes: list[NoteEvent] = []
            for note_index, note in enumerate(track.notes):
                note_path = f"{base}.notes[{note_index}]"
                if not _finite_number(note.pitch) or not 24 <= int(note.pitch) <= 108:
                    adjustments.append(_issue(f"{note_path}.pitch", "fora de 24..108", "clamped"))
                    note.pitch = int(clamp(int(note.pitch), 24, 108))
                if not _finite_number(note.start_beat) or note.start_beat < 0:
                    adjustments.append(_issue(f"{note_path}.start_beat", "-> 0", "clamped"))
                    note.start_beat = 0.0
                if not _finite_number(note.duration_beats) or not 0 < note.duration_beats <= 64:
                    adjustments.append(_issue(f"{note_path}.duration_beats", "-> 0.25", "clamped"))
                    note.duration_beats = 0.25
                note.velocity = int(clamp(note.velocity, 1, 127))
                notes.append(note)
            track.notes = sorted(notes, key=lambda item: (item.start_beat, item.pitch))
            chords = []
            for chord_index, chord in enumerate(track.chords_for_arp):
                chord_path = f"{base}.chords_for_arp[{chord_index}]"
                pitches = [int(p) for p in chord.pitches if _finite_number(p) and 24 <= int(p) <= 108]
                if len(pitches) < 2:
                    adjustments.append(_issue(chord_path, "menos de 2 notas; ignorado", "ignored"))
                    continue
                chord.pitches = sorted(pitches)[:4]
                chord.start_beat = max(0.0, chord.start_beat)
                chord.duration_beats = chord.duration_beats if chord.duration_beats > 0 else 1.0
                chords.append(chord)
            track.chords_for_arp = sorted(chords, key=lambda item: item.start_beat)
            tracks.append(track)
        return CompositionBlueprint(brief=brief, tracks=tracks), adjustments

    errors: list[dict[str, str]] = []
    for index, raw_track in enumerate(tracks_raw):
        if not isinstance(raw_track, dict):
            errors.append(_issue(f"tracks[{index}]", "esperado objeto", "type"))
            continue
        _validate_track_strict(raw_track, f"tracks[{index}]", errors)
    if errors:
        raise SchemaError("blueprint inválido", errors)
    # Sem reparar: from_dict só é chamado depois da checagem estrutural.
    tracks = [TrackScore.from_dict(item) for item in tracks_raw]
    return CompositionBlueprint(brief=brief, tracks=tracks), []


def require_blueprint(data: dict[str, Any]) -> CompositionBlueprint:
    blueprint, _ = validate_blueprint(data, repair=False)
    return blueprint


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
        for position in range(start, len(text)):
            char = text[position]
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
                    candidate = text[start : position + 1]
                    try:
                        value = json.loads(candidate)
                        if isinstance(value, dict):
                            return value
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise SchemaError(
        "não foi possível extrair JSON válido do conteúdo",
        [_issue("$", text[:200], "invalid_json")],
    )


__all__ = [
    "ARP_STEPS",
    "AudioCritique",
    "BEAT_UNITS",
    "BLUEPRINT_SCHEMA",
    "BRIEF_SCHEMA",
    "CRITIQUE_SCHEMA",
    "ChordBlock",
    "CompositionBlueprint",
    "DEFAULT_GM",
    "DEFAULT_GM_GENESIS",
    "DRUM_FAMILY",
    "DRUM_MAP",
    "DRUM_PRIORITY",
    "LAYERS",
    "LIMITS",
    "LOOP_TYPES",
    "MODES",
    "MODE_ARCHETYPES",
    "MODE_PORTUGUESE",
    "MODE_PROGRESSIONS",
    "MusicalBrief",
    "NOTE_NAMES",
    "NOTE_RANGES",
    "NoteEvent",
    "ROLES",
    "ROLE_PRIORITY",
    "ROLE_SUBSTITUTES",
    "SCHEMA_VERSION",
    "SR_DEFAULT",
    "STYLES",
    "STYLE_ALIASES",
    "STYLE_PROFILE",
    "SchemaError",
    "TPQ_DEFAULT",
    "TrackScore",
    "VALID_DRUM_NOTES",
    "bars_to_beats",
    "beats_to_bars",
    "chord_label",
    "chord_root_pc",
    "chord_supported",
    "chord_tone_pcs",
    "clamp",
    "is_layered",
    "loop_start_beat",
    "mode_degree_count",
    "mode_defaults",
    "mode_intervals",
    "normalize_style",
    "parse_chord_symbol",
    "parse_json_content",
    "quarter_beats_per_bar",
    "require_brief",
    "require_blueprint",
    "slugify",
    "supports_degree",
    "total_beats",
    "validate_blueprint",
    "validate_brief",
]
