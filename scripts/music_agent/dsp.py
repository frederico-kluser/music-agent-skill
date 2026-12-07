"""Motores de síntese DSP da music-agent-skill.

Nada aqui chama serviços externos: o áudio é calculado localmente com NumPy,
modelado no hardware real de cada console.

* NES 2A03  — 2 pulsos com duty cycles, triângulo de 32 degraus (4-bit), ruído LFSR.
* Game Boy — pulsos com sweep, canal Wave (32 amostras de 4-bit / 4 volumes), ruído.
* Genesis  — FM de 4 operadores (6 algoritmos), PSG e bateria DAC.
* SNES     — síntese por amostras/tabelas com sabor de interpolação gaussiana,
             8 vozes, eco FIR e luz de reverb.
* Orquestral — instrumentos virtuais aditivos (cordas, metais, harpa, coro...).

Todas as funções são determinísticas (mesmo input -> mesmo array de amostras).
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any, Iterable

import numpy as np

from .schemas import (
    STYLE_PROFILE,
    CompositionBlueprint,
    TrackScore,
    total_beats,
)

SR = 44100


# ---------------------------------------------------------------------------
# Utilitários de sinal
# ---------------------------------------------------------------------------


def midi_to_hz(note: int) -> float:
    return 440.0 * (2.0 ** ((float(note) - 69.0) / 12.0))


def _n_samples(duration: float, sr: int) -> int:
    return max(1, int(round(sr * max(float(duration), 0.0))))


def _fade_edges(signal: np.ndarray, sr: int, fade_in: float = 0.002, fade_out: float = 0.004) -> np.ndarray:
    """Anti-clique: rampa curta nas pontas (o guia usa 2 ms no triângulo)."""
    n = len(signal)
    if n == 0:
        return signal
    in_len = min(n, int(sr * fade_in))
    out_len = min(n, int(sr * fade_out))
    shape = (-1, 1) if signal.ndim > 1 else (-1,)
    if in_len > 1:
        signal[:in_len] *= np.linspace(0.0, 1.0, in_len, dtype=np.float32).reshape(shape)
    if out_len > 1:
        signal[-out_len:] *= np.linspace(1.0, 0.0, out_len, dtype=np.float32).reshape(shape)
    return signal


def _adsr(
    n: int,
    sr: int,
    duration: float,
    attack: float = 0.004,
    decay: float = 0.06,
    sustain: float = 0.7,
    release: float = 0.02,
) -> np.ndarray:
    """Envelope ADSR com tempos em segundos (seguro para notas curtas)."""
    duration = max(float(duration), 1e-4)
    attack = min(max(attack, 1e-4), duration * 0.5)
    decay = min(max(decay, 1e-4), duration * 0.6)
    release = min(max(release, 1e-4), duration * 0.5)
    env = np.empty(n, dtype=np.float32)

    attack_n = min(n, int(sr * attack))
    env[:attack_n] = np.linspace(0.0, 1.0, attack_n, dtype=np.float32) if attack_n else 1.0
    t1 = attack + decay
    decay_n = min(n, int(sr * t1))
    if decay_n > attack_n:
        env[attack_n:decay_n] = np.linspace(1.0, sustain, decay_n - attack_n, dtype=np.float32)
    env[decay_n:] = sustain
    release_n = min(n, int(sr * release))
    if release_n > 1:
        env[-release_n:] *= np.linspace(1.0, 0.0, release_n, dtype=np.float32)
    return env


def lowpass_fft(signal: np.ndarray, cutoff_hz: float, sr: int, order: float = 1.5) -> np.ndarray:
    """Filtro passa-baixas suave no domínio da FFT (determinístico e barato).

    Aceita sinais 1-D (mono) ou 2-D (frames, canais); filtra ao longo do tempo.
    """
    array = np.asarray(signal)
    if cutoff_hz <= 0 or cutoff_hz >= sr / 2 or array.size < 8:
        return array
    squeeze = array.ndim == 1
    work = array[:, None] if squeeze else array
    frames = work.shape[0]
    spectrum = np.fft.rfft(work, axis=0)
    freqs = np.fft.rfftfreq(frames, d=1.0 / sr)
    response = (1.0 / np.sqrt(1.0 + (freqs / float(cutoff_hz)) ** (2.0 * order))).astype(np.float32)
    filtered = np.fft.irfft(spectrum * response[:, None], n=frames, axis=0).astype(np.float32)
    return filtered[:, 0] if squeeze else filtered


def dc_block(signal: np.ndarray) -> np.ndarray:
    return signal - float(np.mean(signal)) if signal.size else signal


def normalize_peak(signal: np.ndarray, ceiling: float = 0.89) -> np.ndarray:
    peak = float(np.max(np.abs(signal))) if signal.size else 0.0
    if peak <= 1e-9:
        return signal
    return (signal * (ceiling / peak)).astype(np.float32)


def soft_clip(signal: np.ndarray, drive: float = 1.0) -> np.ndarray:
    drive = max(0.1, float(drive))
    return (np.tanh(signal * drive) / math.tanh(drive)).astype(np.float32)


def constant_power_pan(pan: float) -> tuple[float, float]:
    """Lei de panning de potência constante (-1 esquerda, +1 direita)."""
    angle = (max(-1.0, min(1.0, float(pan))) + 1.0) * (math.pi / 4.0)
    return math.cos(angle), math.sin(angle)


def smooth_loop_seam(mix: np.ndarray, sr: int, loop_start: int | None, fade_seconds: float = 0.004) -> np.ndarray:
    """Zera a descontinuidade na emenda do loop com micro-fades (4 ms).

    O jogador salta do fim do arquivo para ``loop_start``; sem isto, a diferença
    de amostra (e de reverb) produz um clique audível a cada volta. Um fade de
    4 ms é inaudível musicalmente e elimina o transiente.
    """
    if loop_start is None or mix.size == 0:
        return mix
    fade = max(2, int(sr * fade_seconds))
    fade = min(fade, max(2, loop_start), max(2, len(mix)))
    if loop_start >= 2 and loop_start + fade <= len(mix):
        window = mix[loop_start : loop_start + fade]
        mix[loop_start : loop_start + fade] = window * np.linspace(0.0, 1.0, fade, dtype=np.float32).reshape(-1, 1)
    if len(mix) > fade:
        window = mix[-fade:]
        mix[-fade:] = window * np.linspace(1.0, 0.0, fade, dtype=np.float32).reshape(-1, 1)
    return mix


# ---------------------------------------------------------------------------
# LFSR do NES/Game Boy (ruído)
# ---------------------------------------------------------------------------


@lru_cache(maxsize=4)
def _lfsr_sequence(short_mode: bool, length: int = 65536) -> np.ndarray:
    """Sequência pseudo-aleatória do LFSR de 15 bits (ou modo curto metálico)."""
    lfsr = 0x7FFF
    output = np.empty(length, dtype=np.float32)
    for index in range(length):
        bit = (lfsr ^ (lfsr >> (6 if short_mode else 1))) & 1
        lfsr = (lfsr >> 1) | (bit << 14)
        output[index] = 1.0 if (lfsr & 1) else -1.0
    return output


def render_noise(
    duration: float,
    rate_hz: float = 9000.0,
    metallic: bool = False,
    volume: float = 0.28,
    sr: int = SR,
    decay: float = 14.0,
) -> np.ndarray:
    """Ruído LFSR 15-bit (branco) ou 93-step (metálico), com sample-and-hold."""
    n = _n_samples(duration, sr)
    sequence = _lfsr_sequence(bool(metallic))
    positions = np.floor(np.arange(n, dtype=np.float64) / sr * max(rate_hz, 1.0)).astype(np.int64)
    signal = sequence[positions % len(sequence)].astype(np.float32)
    t = np.arange(n, dtype=np.float32) / float(sr)
    env = np.exp(-decay * t / max(float(duration), 1e-4)).astype(np.float32)
    return _fade_edges(signal * env, sr, 0.0005, 0.004) * float(volume)


# ---------------------------------------------------------------------------
# NES 2A03 / Game Boy
# ---------------------------------------------------------------------------

NES_DUTIES = (0.125, 0.25, 0.5)


def render_pulse(
    freq: float,
    duration: float,
    duty: float = 0.25,
    volume: float = 0.28,
    sr: int = SR,
    *,
    vibrato_hz: float = 0.0,
    vibrato_depth: float = 0.0,
    decay: float = 1.6,
    volume_levels: int = 16,
) -> np.ndarray:
    """Onda de pulso 2A03 com duty cycle, quantização de volume e vibrato opcional."""
    n = _n_samples(duration, sr)
    if freq <= 0:
        return np.zeros(n, dtype=np.float32)
    t = np.arange(n, dtype=np.float32) / float(sr)
    phase_freq = float(freq)
    if vibrato_hz > 0 and vibrato_depth > 0:
        phase = 2.0 * math.pi * freq * t + vibrato_depth * np.sin(2.0 * math.pi * vibrato_hz * t)
    else:
        phase = 2.0 * math.pi * phase_freq * t
    phase = np.mod(phase / (2.0 * math.pi), 1.0)
    wave = np.where(phase < float(duty), 1.0, -1.0).astype(np.float32)
    env = np.exp(-float(decay) * t / max(float(duration), 1e-4)).astype(np.float32)
    env = np.round(env * (volume_levels - 1)) / float(volume_levels - 1)
    signal = wave * env * float(volume)
    return _fade_edges(signal, sr, 0.0008, 0.004)


def render_triangle(
    freq: float,
    duration: float,
    volume: float = 0.38,
    sr: int = SR,
    *,
    levels: int = 32,
) -> np.ndarray:
    """Triângulo 2A03: 32 degraus de 4 bits, volume fixo, corte anti-clique de 2 ms."""
    n = _n_samples(duration, sr)
    if freq <= 0:
        return np.zeros(n, dtype=np.float32)
    t = np.arange(n, dtype=np.float32) / float(sr)
    steps = np.array([15 - index for index in range(16)] + [index for index in range(16)], dtype=np.float32)
    steps = (steps / 7.5) - 1.0
    index = np.floor(np.mod(t * float(freq), 1.0) * levels).astype(np.int32) % len(steps)
    out = steps[index] * float(volume)
    return _fade_edges(out.astype(np.float32), sr, 0.001, 0.002)


def render_wave_channel(
    freq: float,
    duration: float,
    waveform: str = "triangle",
    volume: float = 0.32,
    sr: int = SR,
    *,
    volume_steps: int = 4,
) -> np.ndarray:
    """Canal Wave do Game Boy: 32 amostras de 4 bits, 4 níveis de volume globais."""
    table = _wave_table(waveform)
    n = _n_samples(duration, sr)
    if freq <= 0:
        return np.zeros(n, dtype=np.float32)
    t = np.arange(n, dtype=np.float32) / float(sr)
    phase = np.mod(t * float(freq), 1.0)
    index = np.floor(phase * len(table)).astype(np.int32) % len(table)
    signal = table[index].astype(np.float32) * float(volume)
    # O volume do canal Wave só tem 4 níveis (mudo, 100%, 50%, 25%).
    env = np.exp(-0.6 * t / max(float(duration), 1e-4))
    scale = 1.0 + (volume_steps - 1) * env
    signal = signal * (np.floor(scale) / float(volume_steps))
    return _fade_edges(signal, sr, 0.001, 0.003)


@lru_cache(maxsize=8)
def _wave_table(kind: str) -> np.ndarray:
    base = 32
    if kind == "saw":
        values = np.linspace(-1.0, 1.0, base, endpoint=False)
    elif kind == "square":
        values = np.array([1.0] * (base // 2) + [-1.0] * (base // 2))
    elif kind == "sine":
        values = np.sin(np.linspace(0, 2 * math.pi, base, endpoint=False))
    elif kind == "pulse25":
        values = np.array([1.0] * (base // 4) + [-1.0] * (base - base // 4))
    else:  # triangle
        values = np.array([15 - i for i in range(16)] + [i for i in range(16)], dtype=np.float64)
        values = values / 7.5 - 1.0
    quantized = np.round(values * 7.0) / 7.0  # 4-bit por amostra
    return quantized.astype(np.float32)


# ---------------------------------------------------------------------------
# FM do Genesis (YM2612) — 4 operadores, algoritmos simplificados
# ---------------------------------------------------------------------------

#: Conexões (modulador -> portadora/alvo) em ordem topológica + operadores de saída.
FM_ALGORITHMS: dict[int, tuple[tuple[tuple[int, int], ...], tuple[int, ...]]] = {
    0: (((0, 1), (1, 2), (2, 3)), (3,)),
    1: (((0, 2), (1, 2), (2, 3)), (3,)),
    2: (((0, 3), (1, 2)), (2, 3)),
    3: (((0, 3), (1, 3)), (3,)),
    4: (((0, 1),), (1, 2, 3)),
    5: ((), (0, 1, 2, 3)),
}


@lru_cache(maxsize=32)
def _fm_preset(name: str) -> dict[str, Any]:
    presets: dict[str, dict[str, Any]] = {
        "slap_bass": dict(
            alg=0, ratios=(1.0, 2.0, 1.0, 0.5), index=(3.4, 1.6, 0.0, 0.0),
            levels=(1.0, 0.9, 0.8, 1.0), decays=(9.0, 14.0, 18.0, 2.2),
        ),
        "fm_brass": dict(
            alg=2, ratios=(1.0, 2.0, 3.0, 1.0), index=(2.2, 1.4, 0.0, 0.0),
            levels=(1.0, 0.7, 0.5, 1.0), decays=(1.6, 2.4, 4.0, 0.9),
        ),
        "fm_lead": dict(
            alg=0, ratios=(1.0, 2.0, 1.0, 1.0), index=(4.2, 2.4, 0.0, 0.0),
            levels=(1.0, 0.8, 0.6, 1.0), decays=(1.2, 2.0, 3.0, 0.8),
        ),
        "fm_bell": dict(
            alg=5, ratios=(1.0, 3.5, 7.0, 11.0), index=(0.0, 0.0, 0.0, 0.0),
            levels=(1.0, 0.55, 0.3, 0.18), decays=(2.2, 4.5, 7.0, 9.0),
        ),
        "fm_epiano": dict(
            alg=1, ratios=(1.0, 2.0, 1.0, 1.0), index=(1.4, 0.0, 0.0, 0.0),
            levels=(1.0, 0.4, 0.2, 0.1), decays=(1.6, 3.0, 5.0, 7.0),
        ),
        "fm_pad": dict(
            alg=4, ratios=(1.0, 0.5, 2.0, 1.0), index=(0.5, 0.0, 0.0, 0.0),
            levels=(0.8, 0.5, 0.3, 0.2), decays=(0.6, 1.0, 1.4, 1.8),
        ),
    }
    return presets.get(name, presets["fm_lead"])


def render_fm(
    freq: float,
    duration: float,
    preset: str = "fm_lead",
    volume: float = 0.3,
    sr: int = SR,
    *,
    velocity: float = 1.0,
) -> np.ndarray:
    """Síntese FM de 4 operadores (aproximação do YM2612)."""
    n = _n_samples(duration, sr)
    if freq <= 0:
        return np.zeros(n, dtype=np.float32)
    cfg = _fm_preset(preset)
    t = np.arange(n, dtype=np.float32) / float(sr)
    connections, carriers = FM_ALGORITHMS.get(int(cfg["alg"]), FM_ALGORITHMS[0])
    ratios = cfg["ratios"]
    indices = cfg["index"]
    levels = cfg["levels"]
    decays = cfg["decays"]
    signals: list[np.ndarray | None] = [None, None, None, None]
    for operator in range(4):
        modulation = np.zeros(n, dtype=np.float32)
        for source, target in connections:
            if target == operator and signals[source] is not None:
                modulation += float(indices[source]) * signals[source]  # type: ignore[arg-type]
        phase = 2.0 * math.pi * float(freq) * float(ratios[operator]) * t + modulation
        env = np.exp(-float(decays[operator]) * t / max(float(duration), 1e-4)).astype(np.float32)
        attack = np.linspace(0.0, 1.0, min(n, max(1, int(sr * 0.004))), dtype=np.float32)
        envelope = env
        if attack.size < n:
            envelope = envelope.copy()
            envelope[: attack.size] *= attack
        signals[operator] = np.sin(phase).astype(np.float32) * envelope * float(levels[operator])
    output = np.zeros(n, dtype=np.float32)
    for carrier in carriers:
        if signals[carrier] is not None:
            output += signals[carrier]  # type: ignore[operator]
    output = output / max(1.0, float(len(carriers))) * float(volume) * float(velocity)
    return _fade_edges(output, sr, 0.002, 0.006)


# ---------------------------------------------------------------------------
# Síntese por tabelas de onda / amostras (SNES, orquestral)
# ---------------------------------------------------------------------------

WAVETABLE_PRESETS: dict[str, dict[str, Any]] = {
    "strings": dict(
        harmonics=((1, 1.0), (2, 0.45), (3, 0.28), (4, 0.16), (5, 0.10), (7, 0.06)),
        attack=0.18, decay=0.25, sustain=0.85, release=0.22, vibrato_hz=5.2, vibrato_cents=7.0, detune=6.0,
    ),
    "flute": dict(
        harmonics=((1, 1.0), (2, 0.22), (3, 0.08)),
        attack=0.05, decay=0.1, sustain=0.8, release=0.08, vibrato_hz=5.8, vibrato_cents=6.0, breath=0.05,
    ),
    "harp": dict(
        harmonics=((1, 1.0), (2, 0.5), (3, 0.3), (4, 0.15), (5, 0.08)),
        attack=0.003, decay=0.5, sustain=0.0, release=0.3, pluck=True,
    ),
    "musicbox": dict(
        harmonics=((1, 1.0), (3, 0.4), (6, 0.2), (9, 0.1)),
        attack=0.002, decay=0.35, sustain=0.0, release=0.25, pluck=True,
    ),
    "choir": dict(
        harmonics=((1, 1.0), (2, 0.35), (3, 0.22), (4, 0.12), (6, 0.06)),
        attack=0.22, decay=0.3, sustain=0.8, release=0.3, vibrato_hz=4.6, vibrato_cents=9.0, detune=4.0,
    ),
    "brass": dict(
        harmonics=((1, 1.0), (2, 0.7), (3, 0.55), (4, 0.4), (5, 0.25), (6, 0.16), (7, 0.1)),
        attack=0.03, decay=0.12, sustain=0.75, release=0.09, vibrato_hz=5.0, vibrato_cents=4.0,
    ),
    "horn": dict(
        harmonics=((1, 1.0), (2, 0.5), (3, 0.3), (4, 0.18), (5, 0.1)),
        attack=0.08, decay=0.18, sustain=0.78, release=0.15, vibrato_hz=4.8, vibrato_cents=5.0,
    ),
    "bass": dict(
        harmonics=((1, 1.0), (2, 0.4), (3, 0.15), (4, 0.06)),
        attack=0.008, decay=0.2, sustain=0.6, release=0.06,
    ),
    "piano": dict(
        harmonics=((1, 1.0), (2, 0.55), (3, 0.32), (4, 0.18), (5, 0.1), (6, 0.05)),
        attack=0.003, decay=0.9, sustain=0.0, release=0.4, pluck=True,
    ),
    "guitar": dict(
        harmonics=((1, 1.0), (2, 0.5), (3, 0.28), (4, 0.14), (5, 0.06)),
        attack=0.004, decay=0.55, sustain=0.0, release=0.25, pluck=True,
    ),
    "organ": dict(
        harmonics=((1, 1.0), (2, 0.6), (3, 0.4), (4, 0.3), (6, 0.2), (8, 0.12)),
        attack=0.01, decay=0.05, sustain=0.95, release=0.05,
    ),
    "timpani": dict(
        harmonics=((1, 1.0), (2, 0.3), (3, 0.12)),
        attack=0.004, decay=0.55, sustain=0.0, release=0.4, noise=0.12, pluck=True,
    ),
    "saw_lead": dict(
        harmonics=((1, 1.0), (2, 0.5), (3, 0.33), (4, 0.25), (5, 0.2), (6, 0.16), (7, 0.14), (8, 0.12)),
        attack=0.01, decay=0.12, sustain=0.7, release=0.08, vibrato_hz=5.5, vibrato_cents=6.0,
    ),
    "bell": dict(
        harmonics=((1, 1.0), (3, 0.5), (5, 0.25), (7, 0.15), (11, 0.08)),
        attack=0.002, decay=0.9, sustain=0.0, release=0.5, pluck=True,
    ),
}

#: Programa General MIDI -> preset de instrumento (aproximação por famílias).
GM_TO_PRESET: dict[int, str] = {
    0: "piano", 4: "fm_epiano_piano", 11: "musicbox", 13: "bell", 14: "bell",
    16: "organ", 19: "organ", 24: "guitar", 25: "guitar",
    32: "bass", 33: "bass", 34: "bass", 35: "bass", 36: "bass", 37: "bass", 38: "bass", 39: "bass",
    40: "strings", 41: "strings", 42: "strings", 43: "strings", 44: "strings", 45: "strings",
    46: "harp", 47: "timpani", 48: "strings", 49: "strings", 50: "strings", 51: "strings",
    52: "choir", 53: "choir", 54: "choir", 55: "strings",
    56: "brass", 57: "brass", 58: "brass", 59: "brass", 60: "horn", 61: "brass", 62: "brass", 63: "brass",
    64: "flute", 65: "flute", 66: "flute", 67: "flute", 68: "flute", 69: "flute", 70: "flute", 71: "flute",
    72: "flute", 73: "flute", 74: "flute", 75: "flute",
    80: "saw_lead", 81: "saw_lead", 82: "saw_lead", 83: "saw_lead", 84: "saw_lead", 85: "saw_lead",
    88: "bell", 90: "pad_soft", 91: "pad_soft", 92: "pad_soft", 94: "pad_soft",
}

_PRESET_ALIASES = {"fm_epiano_piano": "piano", "pad_soft": "choir"}


def instrument_for(role: str, gm_program: int, style: str) -> str:
    """Escolhe o preset de timbre a partir do papel e do programa GM."""
    if role == "drums":
        return "drums"
    if role == "percussion":
        return "timpani"
    mapped = GM_TO_PRESET.get(int(gm_program))
    if mapped:
        mapped = _PRESET_ALIASES.get(mapped, mapped)
        if role in ("lead", "harmony_arp", "counter"):
            return mapped
        if mapped in ("bass", "strings", "choir", "brass", "horn", "harp", "piano", "guitar", "organ", "timpani"):
            return mapped
    defaults = {
        "lead": "saw_lead" if style == "orchestral_theme" else "flute",
        "harmony_arp": "harp",
        "bass": "bass",
        "pad": "choir",
        "counter": "horn",
        "strings": "strings",
        "percussion": "timpani",
    }
    return defaults.get(role, "strings")


def render_wavetable(
    freq: float,
    duration: float,
    preset: str = "strings",
    volume: float = 0.3,
    sr: int = SR,
    *,
    velocity: float = 1.0,
) -> np.ndarray:
    """Síntese aditiva com tabela de harmónicos, ADSR, vibrato e ruído de sopro."""
    cfg = WAVETABLE_PRESETS.get(preset) or WAVETABLE_PRESETS["strings"]
    n = _n_samples(duration, sr)
    if freq <= 0:
        return np.zeros(n, dtype=np.float32)
    t = np.arange(n, dtype=np.float32) / float(sr)
    detune = float(cfg.get("detune", 0.0))
    vibrato_hz = float(cfg.get("vibrato_hz", 0.0))
    vibrato_cents = float(cfg.get("vibrato_cents", 0.0))
    phase = 2.0 * math.pi * float(freq) * t
    if vibrato_hz > 0 and vibrato_cents > 0:
        phase = phase + (vibrato_cents / 1200.0) * 2.0 * math.pi * np.sin(
            2.0 * math.pi * vibrato_hz * t
        )
    signal = np.zeros(n, dtype=np.float32)
    for harmonic, amplitude in cfg["harmonics"]:
        h = float(harmonic)
        if h * freq >= sr / 2:
            continue
        signal += float(amplitude) * np.sin(phase * h).astype(np.float32)
    if detune > 0:
        detuned = np.zeros(n, dtype=np.float32)
        factor = 2.0 ** (detune / 1200.0)
        for harmonic, amplitude in cfg["harmonics"][:3]:
            h = float(harmonic)
            if h * freq * factor >= sr / 2:
                continue
            detuned += float(amplitude) * 0.5 * np.sin(phase * h * factor).astype(np.float32)
        signal = 0.72 * signal + 0.28 * detuned
    if cfg.get("pluck"):
        envelope = np.exp(-(1.0 / max(float(cfg.get("decay", 0.4)), 1e-3)) * t)
        sustain = float(cfg.get("sustain", 0.0))
        envelope = envelope * (1.0 - sustain) + sustain
        attack = float(cfg.get("attack", 0.002))
        attack_n = min(n, max(1, int(sr * attack)))
        envelope[:attack_n] *= np.linspace(0.0, 1.0, attack_n, dtype=np.float32)
        release = float(cfg.get("release", 0.2))
        release_n = min(n, max(1, int(sr * release)))
        envelope[-release_n:] *= np.linspace(1.0, 0.0, release_n, dtype=np.float32)
    else:
        envelope = _adsr(
            n,
            sr,
            duration,
            attack=float(cfg.get("attack", 0.02)),
            decay=float(cfg.get("decay", 0.1)),
            sustain=float(cfg.get("sustain", 0.8)),
            release=float(cfg.get("release", 0.1)),
        )
    signal *= envelope
    if cfg.get("noise"):
        signal += render_noise(duration, rate_hz=6000.0, volume=float(cfg["noise"]), sr=sr, decay=8.0)
    if cfg.get("breath"):
        signal += render_noise(duration, rate_hz=9000.0, volume=float(cfg["breath"]), sr=sr, decay=4.0)
    signal = signal * float(volume) * float(velocity)
    return _fade_edges(signal, sr, 0.002, 0.01)


# ---------------------------------------------------------------------------
# Bateria
# ---------------------------------------------------------------------------


def render_drum(
    pitch: int,
    duration: float,
    style: str,
    volume: float = 0.4,
    sr: int = SR,
    *,
    velocity: float = 1.0,
) -> np.ndarray:
    """Bateria por estilo: ruído LFSR (8-bit), DAC (Genesis) ou orquestral."""
    n = _n_samples(duration, sr)
    velocity = max(0.05, min(1.0, float(velocity)))
    if pitch <= 37:  # kick
        n_short = _n_samples(min(duration, 0.16), sr)
        t = np.arange(n_short, dtype=np.float32) / float(sr)
        sweep = 120.0 * np.exp(-18.0 * t) + 45.0
        phase = 2.0 * math.pi * np.cumsum(sweep) / float(sr)
        body = np.sin(phase).astype(np.float32) * np.exp(-16.0 * t)
        click = render_noise(min(duration, 0.012), rate_hz=12000.0, metallic=False, volume=0.6, sr=sr, decay=40.0)
        out = np.zeros(n, dtype=np.float32)
        out[:n_short] = body
        out[: len(click)] += click * 0.5
    elif pitch <= 40:  # snare
        n_short = _n_samples(min(duration, 0.20), sr)
        t = np.arange(n_short, dtype=np.float32) / float(sr)
        body = np.sin(2.0 * math.pi * 190.0 * t).astype(np.float32) * np.exp(-26.0 * t) * 0.5
        noise = render_noise(min(duration, 0.20), rate_hz=7500.0, metallic=False, volume=1.0, sr=sr, decay=18.0)
        out = np.zeros(n, dtype=np.float32)
        out[:n_short] = body[:n_short] + noise[:n_short] * (0.9 if style != "nes_8bit" else 0.7)
    elif pitch <= 44:  # toms
        n_short = _n_samples(min(duration, 0.22), sr)
        t = np.arange(n_short, dtype=np.float32) / float(sr)
        freq = 160.0 + (pitch - 41) * 40.0
        body = np.sin(2.0 * math.pi * freq * t * np.exp(-2.0 * t)).astype(np.float32) * np.exp(-14.0 * t)
        out = np.zeros(n, dtype=np.float32)
        out[:n_short] = body
    elif pitch <= 46:  # open hat
        out = render_noise(min(duration, 0.30), rate_hz=15000.0, metallic=True, volume=1.0, sr=sr, decay=12.0)
    elif pitch <= 49:  # crash
        out = render_noise(min(duration, 0.7), rate_hz=13000.0, metallic=True, volume=1.0, sr=sr, decay=3.0)
    elif pitch <= 51:  # ride
        out = render_noise(min(duration, 0.35), rate_hz=16500.0, metallic=True, volume=1.0, sr=sr, decay=9.0)
    else:  # hats e percussão metálica curta
        out = render_noise(min(duration, 0.08), rate_hz=15500.0, metallic=True, volume=1.0, sr=sr, decay=30.0)
    if len(out) < n:
        out = np.pad(out, (0, n - len(out)))
    return _fade_edges(out[:n] * float(volume) * velocity, sr, 0.0005, 0.004)


# ---------------------------------------------------------------------------
# Renderização da composição
# ---------------------------------------------------------------------------

ROLE_GAIN: dict[str, float] = {
    "drums": 0.95,
    "percussion": 0.55,
    "lead": 0.82,
    "harmony_arp": 0.55,
    "bass": 0.78,
    "pad": 0.48,
    "counter": 0.5,
    "strings": 0.55,
}

GENESIS_FM_PRESET_BY_ROLE: dict[str, str] = {
    "lead": "fm_lead",
    "harmony_arp": "fm_bell",
    "bass": "slap_bass",
    "pad": "fm_pad",
    "counter": "fm_brass",
    "strings": "fm_brass",
    "percussion": "fm_bell",
}


def render_note(
    style: str,
    track: TrackScore,
    pitch: int,
    duration: float,
    velocity: int,
    sr: int = SR,
) -> np.ndarray:
    """Gera uma nota isolada no timbre correto do estilo.</summary>"""
    velocity_norm = max(0.05, min(1.0, velocity / 127.0))
    if track.role in ("drums", "percussion"):
        return render_drum(pitch, duration, style, volume=ROLE_GAIN.get(track.role, 0.6), sr=sr, velocity=velocity_norm)
    freq = midi_to_hz(pitch)
    if style in ("nes_8bit", "gb_8bit"):
        if track.role == "bass":
            if style == "gb_8bit":
                return render_wave_channel(freq, duration, "triangle", volume=0.40, sr=sr) * velocity_norm
            return render_triangle(freq, duration, volume=0.40, sr=sr) * velocity_norm
        if style == "gb_8bit" and track.role == "pad":
            return render_wave_channel(freq, duration, "saw", volume=0.30, sr=sr) * velocity_norm
        duty = float(track.nes_duty)
        if duty not in NES_DUTIES:
            duty = 0.25
        decay = 0.9 if track.role == "lead" else 1.8
        # O 2A03/DMG não tem vibrato contínuo de amplitude; "vibrato" chiptune é
        # feito por arpejo rápido entre semitons. Vibrato senoidal aqui soaria
        # como voz desafinada (o crítico multimodal aponta isso).
        return render_pulse(
            freq,
            duration,
            duty=duty,
            volume=0.30,
            sr=sr,
            decay=decay,
        ) * velocity_norm
    if style == "genesis_16bit":
        preset = GENESIS_FM_PRESET_BY_ROLE.get(track.role, "fm_lead")
        return render_fm(freq, duration, preset=preset, volume=0.32, sr=sr, velocity=velocity_norm)
    preset = instrument_for(track.role, track.gm_program, style)
    volume = 0.36 if track.role == "lead" else 0.3
    return render_wavetable(freq, duration, preset=preset, volume=volume, sr=sr, velocity=velocity_norm)


def _event_offsets(comp: CompositionBlueprint, passes: int) -> list[tuple[float, float]]:
    """Offsets de repetição do loop: ``[(0, 0.0)]`` ou ``[(0, 0.0), (1, loop_beats)]``."""
    if passes <= 1 or comp.brief.loop_type != "loop":
        return [(0, 0.0)]
    return [(0, 0.0), (1, float(comp.brief.loop_bars * comp.brief.beats_per_bar))]


def _render_layer(
    comp: CompositionBlueprint,
    sr: int,
    passes: int,
    tracks: Iterable[TrackScore],
    *,
    wrap: bool,
) -> np.ndarray:
    brief = comp.brief
    style = brief.style
    sec_per_beat = 60.0 / float(brief.bpm)
    total = total_beats(brief)
    render_beats = total + (float(brief.loop_bars * brief.beats_per_bar) if wrap else 0.0)
    n_frames = max(1, int(round(render_beats * sec_per_beat * sr)))
    stereo = np.zeros((n_frames, 2), dtype=np.float32)
    intro_beats = float(brief.intro_bars * brief.beats_per_bar)
    offsets = _event_offsets(comp, passes) if wrap else [(0, 0.0)]

    for track in tracks:
        gain = ROLE_GAIN.get(track.role, 0.5)
        left_gain, right_gain = constant_power_pan(track.pan)
        for note in track.notes:
            repeat_offsets = [0.0]
            if wrap and len(offsets) > 1 and note.start_beat >= intro_beats - 1e-6:
                repeat_offsets.append(offsets[1][1])
            for shift in repeat_offsets:
                start = (note.start_beat + shift) * sec_per_beat
                start_index = int(round(start * sr))
                if start_index >= n_frames:
                    continue
                segment = render_note(
                    style,
                    track,
                    note.pitch,
                    note.duration_beats * sec_per_beat,
                    note.velocity,
                    sr=sr,
                )
                segment = segment * gain
                end_index = min(n_frames, start_index + len(segment))
                length = end_index - start_index
                if length <= 0:
                    continue
                stereo[start_index:end_index, 0] += segment[:length] * left_gain
                stereo[start_index:end_index, 1] += segment[:length] * right_gain
    return stereo


@lru_cache(maxsize=4)
def _reverb_ir(style: str, sr: int) -> tuple[np.ndarray, np.ndarray]:
    """IR sintética estéreo (decay exponencial + ruído filtrado) por estilo."""
    if style == "snes_16bit":
        length_s, decay = 0.32, 7.0
    elif style == "orchestral_theme":
        length_s, decay = 0.9, 4.5
    else:
        raise ValueError(f"estilo sem reverb: {style}")
    n = int(sr * length_s)
    t = np.arange(n, dtype=np.float32) / float(sr)
    envelope = np.exp(-decay * t).astype(np.float32)
    rng = np.random.default_rng(20261206 if style == "snes_16bit" else 20261207)
    left = rng.standard_normal(n).astype(np.float32)
    right = rng.standard_normal(n).astype(np.float32)
    left = lowpass_fft(left * envelope, 5000.0, sr)
    right = lowpass_fft(right * envelope, 4500.0, sr)
    left[0] += 1.0
    right[0] += 0.9
    return normalize_peak(left, 0.4), normalize_peak(right, 0.4)


def add_reverb(stereo: np.ndarray, sr: int, style: str, wet: float = 0.22) -> np.ndarray:
    """Convolução FFT com IR sintética (aproxima o eco FIR do S-DSP)."""
    if style not in ("snes_16bit", "orchestral_theme"):
        return stereo
    ir_left, ir_right = _reverb_ir(style, sr)
    n_fft = 1 << int(math.ceil(math.log2(max(2, len(stereo) + len(ir_left)))))
    out = np.empty_like(stereo)
    for channel, ir in ((0, ir_left), (1, ir_right)):
        spectrum = np.fft.rfft(stereo[:, channel], n=n_fft)
        ir_spectrum = np.fft.rfft(ir, n=n_fft)
        wet_signal = np.fft.irfft(spectrum * ir_spectrum, n=n_fft)[: len(stereo)]
        out[:, channel] = stereo[:, channel] * (1.0 - wet) + wet_signal.astype(np.float32) * wet
    return out


def render_composition(
    comp: CompositionBlueprint,
    sr: int = SR,
    *,
    stems: bool = False,
    wrap: bool | None = None,
) -> dict[str, Any]:
    """Renderiza a composição inteira em estéreo float32 (e opcionalmente stems).

    ``wrap=True`` ativa o *reverb-tail wrap-around*: guarda ``[Intro + Loop1 +
    Loop2]`` e coloca o ponto de loop no início da passagem 2, para o eco
    atravessar a emenda sem clique.
    """
    brief = comp.brief
    profile = STYLE_PROFILE[brief.style]
    if wrap is None:
        wrap = bool(profile["reverb"]) and brief.loop_type == "loop"
    if brief.loop_type == "one_shot":
        wrap = False
    passes = 2 if wrap else 1

    mix = _render_layer(comp, sr, passes, comp.tracks, wrap=wrap)
    if profile["reverb"]:
        mix = add_reverb(mix, sr, brief.style, wet=0.22 if brief.style == "snes_16bit" else 0.26)
    if brief.style in ("nes_8bit", "gb_8bit", "genesis_16bit"):
        mix = lowpass_fft(mix, float(profile["lowpass_hz"]), sr, order=1.2)
    mix = dc_block(mix)
    mix = normalize_peak(mix)
    mix = soft_clip(mix, 1.15)
    mix = normalize_peak(mix)
    mix = _fade_edges(mix, sr, 0.002, 0.004)

    sec_per_beat = 60.0 / float(brief.bpm)
    intro_frames = int(round(float(brief.intro_bars * brief.beats_per_bar) * sec_per_beat * sr))
    loop_frames = int(round(float(brief.loop_bars * brief.beats_per_bar) * sec_per_beat * sr))
    if brief.loop_type == "loop":
        if wrap:
            loop_start = intro_frames + loop_frames
            loop_end = len(mix) - 1
        else:
            loop_start = intro_frames
            loop_end = len(mix) - 1
        loop_start = max(0, min(loop_start, len(mix) - 2))
        loop_end = max(loop_start + 1, min(loop_end, len(mix) - 1))
    else:
        loop_start = None
        loop_end = None

    if brief.loop_type == "loop":
        mix = smooth_loop_seam(mix, sr, loop_start, fade_seconds=0.004)

    result: dict[str, Any] = {
        "audio": mix,
        "sr": sr,
        "loop_start": loop_start,
        "loop_end": loop_end,
        "wrap": wrap,
        "duration": round(len(mix) / float(sr), 6),
        "style": brief.style,
        "layers": sorted({track.layer for track in comp.tracks}),
        "tracks": len(comp.tracks),
        "notes": comp.notes_by_beat(),
    }
    if stems:
        stem_audio: dict[str, np.ndarray] = {}
        for layer in result["layers"]:
            layer_tracks = [track for track in comp.tracks if track.layer == layer]
            if not layer_tracks:
                continue
            stem_mix = _render_layer(comp, sr, passes, layer_tracks, wrap=wrap)
            if profile["reverb"]:
                stem_mix = add_reverb(stem_mix, sr, brief.style, wet=0.18)
            stem_mix = normalize_peak(stem_mix)
            stem_mix = _fade_edges(stem_mix, sr, 0.002, 0.004)
            stem_audio[layer] = stem_mix
        result["stems"] = stem_audio
    return result


def preview_waveform(audio: np.ndarray, bins: int = 48) -> list[float]:
    """Mini-waveform ASCII/normalizada para relatórios (determinística)."""
    if audio.ndim > 1:
        mono = np.mean(audio, axis=1)
    else:
        mono = audio
    if len(mono) < bins:
        return [0.0] * bins
    step = len(mono) // bins
    values = [float(np.max(np.abs(mono[index * step : (index + 1) * step]))) for index in range(bins)]
    peak = max(values) or 1.0
    return [round(value / peak, 3) for value in values]
