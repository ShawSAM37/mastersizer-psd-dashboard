"""Particle-size statistics from a cumulative (volume-undersize) curve.

Everything here works from what a Mastersizer report gives you: a list of
sizes in micrometres and the % of sample volume finer than each size.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Metrics:
    d10: float          # 10 % of the volume is finer than this (um)
    d50: float          # median size (um)
    d90: float          # 90 % of the volume is finer than this (um)
    span: float         # (d90 - d10) / d50 -- width of the distribution
    d43: float          # volume-weighted mean, De Brouckere (um)
    d32: float          # surface-weighted mean, Sauter (um)
    uniformity: float   # mean absolute deviation from the median, relative
    ssa: float          # specific surface area (m^2/g) for the given density

    def as_dict(self) -> dict:
        return {k: round(v, 4) for k, v in asdict(self).items()}


def percentile_size(sizes: list[float], cum: list[float], pct: float) -> float:
    """Size at which the cumulative curve crosses `pct`, interpolated in log-size."""
    if not sizes or len(sizes) != len(cum):
        raise ValueError("sizes and cum must be non-empty and the same length")
    if pct <= cum[0]:
        return sizes[0]
    for i in range(1, len(sizes)):
        if cum[i] >= pct:
            c0, c1 = cum[i - 1], cum[i]
            if c1 == c0:
                return sizes[i]
            frac = (pct - c0) / (c1 - c0)
            return math.exp(math.log(sizes[i - 1]) + frac * (math.log(sizes[i]) - math.log(sizes[i - 1])))
    return sizes[-1]


def bins(sizes: list[float], cum: list[float]) -> list[tuple[float, float]]:
    """(geometric mid-size, volume %) for every size class with material in it."""
    out = []
    for i in range(1, len(sizes)):
        vol = cum[i] - cum[i - 1]
        if vol > 0:
            out.append((math.sqrt(sizes[i - 1] * sizes[i]), vol))
    return out


def compute(sizes: list[float], cum: list[float], density: float = 1.0) -> Metrics:
    """All summary statistics. `density` in g/cm^3 (only affects SSA)."""
    d10, d50, d90 = (percentile_size(sizes, cum, p) for p in (10, 50, 90))
    b = bins(sizes, cum)
    total = sum(v for _, v in b)
    if total <= 0:
        raise ValueError("cumulative curve never rises: no material in any size class")
    d43 = sum(v * d for d, v in b) / total
    d32 = total / sum(v / d for d, v in b)
    uniformity = sum(v * abs(d50 - d) for d, v in b) / (d50 * total)
    return Metrics(
        d10=d10, d50=d50, d90=d90,
        span=(d90 - d10) / d50,
        d43=d43, d32=d32,
        uniformity=uniformity,
        ssa=6.0 / (d32 * density),
    )


def frequency(sizes: list[float], cum: list[float]) -> list[tuple[float, float]]:
    """Volume % per size class, normalised per log-decade so classes of
    different widths are comparable -- the curve the instrument plots."""
    out = []
    for i in range(1, len(sizes)):
        width = math.log10(sizes[i]) - math.log10(sizes[i - 1])
        out.append((math.sqrt(sizes[i - 1] * sizes[i]), (cum[i] - cum[i - 1]) / width / 10))
    return out
