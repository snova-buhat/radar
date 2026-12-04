"""Mode-specific regimen calculations. Missing clinical inputs remain missing."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
import math

from .econ_engine import DAYS_PER_MONTH


@dataclass(frozen=True)
class RegimenSpec:
    mode: str  # fixed_course, cyclic, until_discontinuation, combination
    price_per_pack: Optional[float]
    pack_unit_count: Optional[float]
    units_per_dose: Optional[float]
    doses_per_cycle: Optional[float] = None
    cycle_days: Optional[float] = None
    fixed_cycles: Optional[float] = None
    duration_months: Optional[float] = None
    persistence: Optional[tuple[float, ...]] = None
    body_weight_kg: Optional[float] = None
    dose_per_kg: Optional[float] = None
    bsa_m2: Optional[float] = None
    dose_per_m2: Optional[float] = None
    components: tuple["RegimenSpec", ...] = ()
    sharing_allowed: bool = False
    model_version: str = "1.0"


def calculate_regimen(spec: RegimenSpec) -> dict:
    if spec.mode not in {"fixed_course", "cyclic", "until_discontinuation", "combination"}:
        raise ValueError("unknown regimen mode")
    if spec.mode == "combination":
        if not spec.components:
            return _missing("components")
        rows = [calculate_regimen(c) for c in spec.components]
        missing = sorted({m for r in rows for m in r["missing"]})
        if missing:
            return _missing(*missing)
        return {"mode": spec.mode, "model_version": spec.model_version,
                "packs_per_patient": sum(r["packs_per_patient"] for r in rows),
                "cost_per_patient": sum(r["cost_per_patient"] for r in rows), "components": rows,
                "missing": [], "assumptions": ["Компоненты рассчитаны отдельно; синергия/совместное использование не моделируются"]}
    dose = spec.units_per_dose
    if spec.body_weight_kg is not None or spec.dose_per_kg is not None:
        if spec.body_weight_kg is None or spec.dose_per_kg is None:
            return _missing("body_weight_kg", "dose_per_kg")
        dose = spec.body_weight_kg * spec.dose_per_kg
    if spec.bsa_m2 is not None or spec.dose_per_m2 is not None:
        if spec.bsa_m2 is None or spec.dose_per_m2 is None:
            return _missing("bsa_m2", "dose_per_m2")
        dose = spec.bsa_m2 * spec.dose_per_m2
    missing = [k for k, v in (("dose", dose), ("pack_unit_count", spec.pack_unit_count),
                              ("price_per_pack", spec.price_per_pack), ("doses_per_cycle", spec.doses_per_cycle)) if v is None]
    if missing:
        return _missing(*missing)
    vals = [dose, spec.pack_unit_count, spec.price_per_pack, spec.doses_per_cycle]
    if any(not math.isfinite(float(v)) or v <= 0 for v in vals):
        raise ValueError("доза, фасовка, цена и число доз должны быть конечными и > 0")
    packs_dose = float(dose) / float(spec.pack_unit_count)
    packs_dose = packs_dose if spec.sharing_allowed else math.ceil(packs_dose - 1e-12)
    cycles: Optional[float]
    if spec.mode == "fixed_course":
        cycles = spec.fixed_cycles
        if cycles is None and spec.duration_months is not None and spec.cycle_days:
            cycles = spec.duration_months * DAYS_PER_MONTH / spec.cycle_days
        if cycles is None:
            return _missing("fixed_cycles_or_duration_months", "cycle_days")
        persistence = [1.0] * math.ceil(cycles)
        if cycles < len(persistence): persistence[-1] = cycles - math.floor(cycles)
    elif spec.mode == "cyclic":
        if spec.fixed_cycles is None:
            return _missing("fixed_cycles")
        persistence = [1.0] * math.ceil(spec.fixed_cycles)
        if spec.fixed_cycles < len(persistence): persistence[-1] = spec.fixed_cycles - math.floor(spec.fixed_cycles)
    else:
        if not spec.persistence:
            return _missing("persistence_curve")
        persistence = list(spec.persistence)
        if any(not 0 <= p <= 1 for p in persistence) or any(a < b for a, b in zip(persistence, persistence[1:])):
            raise ValueError("persistence должна быть невозрастающей в диапазоне 0..1")
    pack_cycles = sum(persistence) * packs_dose * float(spec.doses_per_cycle)
    return {"mode": spec.mode, "model_version": spec.model_version, "packs_per_patient": pack_cycles,
            "cost_per_patient": pack_cycles * float(spec.price_per_pack), "missing": [],
            "assumptions": ["Результат сценарный; пропуски терапии/отмены учитываются только если отражены в persistence"]}


def _missing(*fields):
    return {"mode": "missing", "model_version": "1.0", "packs_per_patient": None,
            "cost_per_patient": None, "missing": list(fields), "assumptions": []}
