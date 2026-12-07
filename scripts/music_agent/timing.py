"""Tempo musical, métrica e regiões de loop com uma única convenção.

Convenções públicas deste módulo (fonte da verdade para o resto da skill):

* ``start_beat`` e ``duration_beats`` são medidos em **semínimas** (tempo 4/4
  clássico). Um compasso tem ``beats_per_bar * 4 / beat_unit`` semínimas.
* BPM é sempre **semínimas por minuto**, independentemente do denominador.
* ``LoopRegion`` usa ``start`` inclusivo e ``end`` **inclusivo**, ambos em
  amostras; ``length = end - start + 1``. O chunk RIFF ``smpl`` também é
  inclusivo, o que evita conversões divergentes entre WAV, OGG e manifestos.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .schemas import (
    MusicalBrief,
    total_beats,
)


def seconds_per_quarter(bpm: float) -> float:
    bpm = float(bpm)
    if not math.isfinite(bpm) or bpm <= 0:
        raise ValueError(f"BPM inválido: {bpm!r}")
    return 60.0 / bpm


def quarters_per_bar(brief: MusicalBrief) -> float:
    """Semínimas por compasso para a métrica declarada (4/4 -> 4)."""
    numerator = float(brief.beats_per_bar)
    denominator = float(getattr(brief, "beat_unit", 4) or 4)
    return numerator * 4.0 / denominator


def quarters_for_bars(brief: MusicalBrief, bars: float) -> float:
    return float(bars) * quarters_per_bar(brief)


def bar_index_at(quarter: float, brief: MusicalBrief) -> int:
    qpb = quarters_per_bar(brief)
    return int(math.floor(max(0.0, float(quarter)) / qpb + 1e-9))


def measure_label(brief: MusicalBrief) -> str:
    return f"{brief.beats_per_bar}/{getattr(brief, 'beat_unit', 4)}"


def bars_needed_for_seconds(brief: MusicalBrief, seconds: float) -> float:
    spq = seconds_per_quarter(brief.bpm)
    return float(seconds) / (spq * quarters_per_bar(brief))


def duration_seconds(brief: MusicalBrief) -> float:
    return total_beats(brief) * seconds_per_quarter(brief.bpm)


def frames_for_quarters(quarters: float, bpm: float, sr: int) -> int:
    return max(0, int(round(float(quarters) * seconds_per_quarter(bpm) * int(sr))))


def frames_for_seconds(seconds: float, sr: int) -> int:
    return max(0, int(round(float(seconds) * int(sr))))


def loop_start_quarters(brief: MusicalBrief) -> float:
    """Início do loop em semínimas (fim da intro)."""
    return quarters_for_bars(brief, brief.intro_bars)


def loop_length_quarters(brief: MusicalBrief) -> float:
    return quarters_for_bars(brief, brief.loop_bars)


def total_quarters(brief: MusicalBrief) -> float:
    return loop_start_quarters(brief) + loop_length_quarters(brief)


@dataclass(frozen=True)
class LoopRegion:
    """Região de loop em amostras; ``end`` é o índice final **inclusivo**."""

    start: int
    end: int

    def __post_init__(self) -> None:
        if self.start < 0:
            raise ValueError(f"loop start negativo: {self.start}")
        if self.end < self.start:
            raise ValueError(f"loop end {self.end} antes do start {self.start}")

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    @property
    def end_exclusive(self) -> int:
        return self.end + 1

    @classmethod
    def from_start_length(cls, start: int, length: int) -> "LoopRegion":
        if length <= 0:
            raise ValueError(f"comprimento de loop inválido: {length}")
        return cls(start=int(start), end=int(start) + int(length) - 1)

    @classmethod
    def from_start_end_exclusive(cls, start: int, end_exclusive: int) -> "LoopRegion":
        return cls(start=int(start), end=int(end_exclusive) - 1)

    def validate_frames(self, n_frames: int, *, allow_full: bool = False) -> None:
        """Garante que a região cabe no arquivo (``end`` <= último frame)."""
        if n_frames <= 0:
            raise ValueError("arquivo sem frames")
        if self.start >= n_frames:
            raise ValueError(f"loop start {self.start} fora de {n_frames} frames")
        upper = n_frames - 1
        if self.end > upper:
            raise ValueError(f"loop end {self.end} fora de {n_frames} frames (máximo {upper})")
        if not allow_full and self.length >= n_frames:
            raise ValueError("loop cobre o arquivo inteiro; não é um loop de regi��o")

    def seconds(self, sr: int) -> dict[str, float]:
        return {
            "start": round(self.start / float(sr), 9),
            "length": round(self.length / float(sr), 9),
        }

    def to_dict(self, sr: int) -> dict[str, Any]:
        return {
            "start_samples": self.start,
            "end_samples": self.end,
            "end_exclusive_samples": self.end_exclusive,
            "length_samples": self.length,
            "start_seconds": round(self.start / float(sr), 9),
            "length_seconds": round(self.length / float(sr), 9),
            "inclusive_end": True,
        }


@dataclass(frozen=True)
class RenderGrid:
    """Grade de frames coerente para render, metadados e export."""

    sr: int
    intro_frames: int
    loop_frames: int
    passes: int
    total_frames: int

    @property
    def loop_region(self) -> LoopRegion:
        if self.passes >= 2:
            start = self.intro_frames + self.loop_frames
            return LoopRegion(start=start, end=self.total_frames - 1)
        return LoopRegion(start=self.intro_frames, end=self.total_frames - 1)

    @property
    def reference_region(self) -> LoopRegion:
        """Região gravada no chunk ``smpl`` (mesma do loop de reprodução)."""
        return self.loop_region

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_rate": self.sr,
            "intro_frames": self.intro_frames,
            "loop_frames": self.loop_frames,
            "passes": self.passes,
            "total_frames": self.total_frames,
            **self.loop_region.to_dict(self.sr),
        }


def render_grid(brief: MusicalBrief, sr: int, *, wrap: bool) -> RenderGrid:
    """Calcula a grade em frames inteiros, sem recontar por outra fórmula.

    O áudio é ``[Intro][Loop]`` sem reverb e ``[Intro][Loop][Loop]`` com
    *wrap-around* (reverb/eco). O ponto de loop com wrap é o início da segunda
    passagem, exatamente ``intro_frames + loop_frames``.
    """
    sr = int(sr)
    if sr < 8000:
        raise ValueError(f"sample rate inválido: {sr}")
    intro = frames_for_quarters(loop_start_quarters(brief), brief.bpm, sr)
    loop = frames_for_quarters(loop_length_quarters(brief), brief.bpm, sr)
    passes = 2 if (wrap and brief.loop_type == "loop") else 1
    if brief.loop_type == "one_shot":
        passes = 1
    total = intro + passes * loop
    return RenderGrid(sr=sr, intro_frames=intro, loop_frames=loop, passes=passes, total_frames=total)


def loop_region_for_brief(brief: MusicalBrief, sr: int, *, wrap: bool) -> LoopRegion:
    grid = render_grid(brief, sr, wrap=wrap)
    region = grid.loop_region
    region.validate_frames(grid.total_frames, allow_full=True)
    return region


def beats_in_bars(bars: float, brief: MusicalBrief) -> float:
    return quarters_for_bars(brief, bars)


def bar_starts(brief: MusicalBrief) -> list[float]:
    """Inícios de todos os compassos (quarter beats), inclusive a intro."""
    qpb = quarters_per_bar(brief)
    return [index * qpb for index in range(int(brief.intro_bars + brief.loop_bars))]


def snap_to_grid(value: float, step: float) -> float:
    if step <= 0:
        return float(value)
    return round(float(value) / step) * step


def clamp_inside_bar(start: float, duration: float, bar_start: float, qpb: float) -> tuple[float, float]:
    """Ajusta um evento para não transbordar o compasso."""
    start = max(float(bar_start), min(float(start), float(bar_start) + qpb))
    duration = max(0.0, min(float(duration), float(bar_start) + qpb - start))
    return start, duration


__all__ = [
    "LoopRegion",
    "RenderGrid",
    "bars_needed_for_seconds",
    "bar_index_at",
    "bar_starts",
    "beats_in_bars",
    "clamp_inside_bar",
    "duration_seconds",
    "frames_for_quarters",
    "frames_for_seconds",
    "loop_length_quarters",
    "loop_region_for_brief",
    "loop_start_quarters",
    "measure_label",
    "quarters_for_bars",
    "quarters_per_bar",
    "render_grid",
    "seconds_per_quarter",
    "snap_to_grid",
    "total_quarters",
]
