from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

from .conventions import CompoundingConvention


@dataclass(frozen=True)
class CurveNode:
    tenor_years: float
    zero_rate: float


class InterpolationMethod(str, Enum):
    LINEAR = "linear"
    HERMITE = "hermite"


class ZeroCurve:
    def __init__(
        self,
        nodes: list[CurveNode],
        interpolation: InterpolationMethod = InterpolationMethod.LINEAR,
        compounding: CompoundingConvention = CompoundingConvention.ANNUAL,
        spread_curve: "ZeroCurve | None" = None,
        valuation_spread: float = 0.0,
    ) -> None:
        if len(nodes) < 2:
            raise ValueError("ZeroCurve requires at least two nodes")
        ordered = sorted(nodes, key=lambda node: node.tenor_years)
        self._times = [node.tenor_years for node in ordered]
        self._rates = [node.zero_rate for node in ordered]
        self.interpolation = interpolation
        self.compounding = compounding
        self.spread_curve = spread_curve
        self.valuation_spread = valuation_spread
        self._slopes = self._build_slopes() if interpolation == InterpolationMethod.HERMITE else None

    @property
    def nodes(self) -> list[CurveNode]:
        return [CurveNode(tenor_years=time, zero_rate=rate) for time, rate in zip(self._times, self._rates)]

    def with_valuation_spread(self, valuation_spread: float) -> "ZeroCurve":
        return ZeroCurve(
            nodes=self.nodes,
            interpolation=self.interpolation,
            compounding=self.compounding,
            spread_curve=self.spread_curve,
            valuation_spread=self.valuation_spread + valuation_spread,
        )

    def zero_rate(self, tenor_years: float) -> float:
        if tenor_years <= 0.0:
            base = self._rates[0]
        elif tenor_years <= self._times[0]:
            base = self._rates[0]
        elif tenor_years >= self._times[-1]:
            base = self._rates[-1]
        else:
            index = next(i for i in range(len(self._times) - 1) if self._times[i] <= tenor_years <= self._times[i + 1])
            base = (
                self._hermite_interpolate(index, tenor_years)
                if self.interpolation == InterpolationMethod.HERMITE
                else self._linear_interpolate(index, tenor_years)
            )

        spread = self.spread_curve.zero_rate(tenor_years) if self.spread_curve is not None else 0.0
        return base + spread + self.valuation_spread

    def discount_factor(self, tenor_years: float) -> float:
        tenor = max(tenor_years, 0.0)
        rate = self.zero_rate(tenor)
        if self.compounding == CompoundingConvention.CONTINUOUS:
            return math.exp(-rate * tenor)
        return (1.0 + rate) ** (-tenor)

    def _linear_interpolate(self, index: int, tenor_years: float) -> float:
        x0 = self._times[index]
        x1 = self._times[index + 1]
        y0 = self._rates[index]
        y1 = self._rates[index + 1]
        weight = (tenor_years - x0) / (x1 - x0)
        return y0 + weight * (y1 - y0)

    def _build_slopes(self) -> list[float]:
        x = self._times
        y = self._rates
        n = len(x)
        h = [x[i + 1] - x[i] for i in range(n - 1)]
        delta = [(y[i + 1] - y[i]) / h[i] for i in range(n - 1)]
        slopes = [0.0] * n
        slopes[0] = delta[0]
        slopes[-1] = delta[-1]
        for i in range(1, n - 1):
            if delta[i - 1] == 0.0 or delta[i] == 0.0 or delta[i - 1] * delta[i] <= 0.0:
                slopes[i] = 0.0
                continue
            w1 = 2.0 * h[i] + h[i - 1]
            w2 = h[i] + 2.0 * h[i - 1]
            slopes[i] = (w1 + w2) / (w1 / delta[i - 1] + w2 / delta[i])
        return slopes

    def _hermite_interpolate(self, index: int, tenor_years: float) -> float:
        x0 = self._times[index]
        x1 = self._times[index + 1]
        y0 = self._rates[index]
        y1 = self._rates[index + 1]
        m0 = self._slopes[index]
        m1 = self._slopes[index + 1]
        h = x1 - x0
        t = (tenor_years - x0) / h
        h00 = (2 * t**3) - (3 * t**2) + 1
        h10 = t**3 - (2 * t**2) + t
        h01 = (-2 * t**3) + (3 * t**2)
        h11 = t**3 - t**2
        return h00 * y0 + h10 * h * m0 + h01 * y1 + h11 * h * m1
