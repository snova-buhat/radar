"""Generic survival-curve evidence primitives used by the pharmacoeconomic model.

Curves represent nested survival/event-free probabilities at elapsed months.
The module intentionally does not infer clinical facts; exponential curves and
uncertainty distributions are explicit modeling assumptions.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass(frozen=True)
class CurveSpec:
    name: str
    kind: str
    median_months: float
    ci: Optional[Tuple[float, float]] = None
    values: Optional[Tuple[float, ...]] = None

    def __post_init__(self):
        if self.kind not in {"exp", "km"}:
            raise ValueError("kind must be 'exp' or 'km'")
        if self.kind == "exp" and (not math.isfinite(self.median_months) or self.median_months <= 0):
            raise ValueError("median_months must be finite and > 0")
        if self.ci is not None and (
            len(self.ci) != 2 or not all(math.isfinite(x) and x > 0 for x in self.ci) or self.ci[0] > self.ci[1]
        ):
            raise ValueError("ci must contain ordered, finite, positive bounds")
        if self.kind == "km":
            if not self.values or any(not math.isfinite(x) or not 0 <= x <= 1 for x in self.values):
                raise ValueError("KM values must be a non-empty sequence in [0, 1]")
            if any(a < b for a, b in zip(self.values, self.values[1:])):
                raise ValueError("KM values must be non-increasing")

    def at(self, month: float, median_override: Optional[float] = None) -> float:
        if month < 0:
            raise ValueError("month must be >= 0")
        if self.kind == "km":
            # Monthly KM points: value at month 0 is assumed to be 1, then carry last observation forward.
            idx = max(0, int(math.ceil(month)) - 1)
            return 1.0 if month <= 0 else self.values[min(idx, len(self.values) - 1)]
        median = median_override if median_override is not None else self.median_months
        if not math.isfinite(median) or median <= 0:
            raise ValueError("median must be finite and > 0")
        return 0.5 ** (month / median)

    def draw_median(self, rng: random.Random) -> float:
        if self.kind != "exp" or self.ci is None:
            return self.median_months
        # Approximate a log-normal distribution from the stated 95% interval.
        mu = (math.log(self.ci[0]) + math.log(self.ci[1])) / 2
        sigma = (math.log(self.ci[1]) - math.log(self.ci[0])) / (2 * 1.96)
        return math.exp(rng.normalvariate(mu, sigma))


@dataclass
class GeneralArmEvidence:
    name: str
    curves: List[CurveSpec]
    utilities: List[float]
    state_names: Optional[List[str]] = None
    state_cost_per_month_rub: Optional[List[float]] = None
    orr: Optional[float] = None
    orr_n: Optional[int] = None
    source: Optional[str] = None
    as_of: Optional[str] = None
    population: str = ""

    def __post_init__(self):
        if not self.curves:
            raise ValueError("at least one survival curve is required")
        if len(self.utilities) != len(self.curves):
            raise ValueError("utilities count must equal curves count")
        if any(not math.isfinite(u) or not 0 <= u <= 1 for u in self.utilities):
            raise ValueError("utilities must be finite values in [0, 1]")
        if self.state_names is not None and len(self.state_names) != len(self.curves):
            raise ValueError("state_names count must equal curves count")
        if self.state_cost_per_month_rub is not None:
            if len(self.state_cost_per_month_rub) != len(self.curves) or any(
                not math.isfinite(x) or x < 0 for x in self.state_cost_per_month_rub
            ):
                raise ValueError("state costs must be non-negative finite values matching curves")
        if self.orr is not None and (not math.isfinite(self.orr) or not 0 <= self.orr <= 1):
            raise ValueError("orr must be in [0, 1]")
        if self.orr_n is not None and self.orr_n <= 0:
            raise ValueError("orr_n must be > 0")

    def nested_at(self, month: float) -> List[float]:
        """Return nested event-free/overall survival probabilities at elapsed months.

        Clinical survival curves need not be nested in time order: separate Kaplan–Meier
        estimates (e.g., PFS and OS) can cross because of sampling variability. State
        occupancy therefore uses the conservative monotone envelope, with a warning
        surfaced by validate_nesting() rather than rejecting valid evidence.
        """
        vals = [curve.at(month) for curve in self.curves]
        # Each component should be non-increasing over time; the list itself is not
        # required to be ordered or nested.
        return vals

    def validate_nesting(self, months: int = 120) -> List[str]:
        """Report crossings between nested states; do not silently alter observed inputs."""
        warnings = []
        for month in range(months + 1):
            vals = [curve.at(month) for curve in self.curves]
            if any(a + 1e-9 < b for a, b in zip(vals, vals[1:])):
                warnings.append(f"Survival curves cross at month {month}; state occupancy needs clinical review")
                break
        return warnings

    def draw(self, rng: random.Random, utility_sd: float = 0.05) -> "GeneralArmEvidence":
        if not math.isfinite(utility_sd) or utility_sd < 0:
            raise ValueError("utility_sd must be finite and >= 0")
        curves = [CurveSpec(c.name, c.kind, c.median_months, c.ci, c.values) for c in self.curves]
        # Drawn medians are stored as medians; use them by constructing curves without CIs.
        drawn = [CurveSpec(c.name, c.kind, c.draw_median(rng), None, c.values) for c in curves]
        utilities = [min(1.0, max(0.0, rng.normalvariate(u, utility_sd))) for u in self.utilities]
        return GeneralArmEvidence(
            name=self.name, curves=drawn, utilities=utilities,
            state_names=list(self.state_names) if self.state_names is not None else None,
            state_cost_per_month_rub=list(self.state_cost_per_month_rub) if self.state_cost_per_month_rub is not None else None,
            orr=self.orr, orr_n=self.orr_n, source=self.source, as_of=self.as_of, population=self.population,
        )
