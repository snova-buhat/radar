"""
cohort_model.py (v3) — п.4 (цепочка стадий, поток vs контингент, пересечения подгрупп) и п.14 (регионы).
"""
from __future__ import annotations
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Dict, List, Optional, Any, Tuple
from .econ_engine import CohortParams, calc_patient_funnel, calc_course_cost_per_patient, RegimenCostParams, calc_cagr


@dataclass
class StageFilter:
    name: str
    share: float                       # доля от предыдущего узла
    tag: str = "оценка"
    source: Optional[str] = None
    as_of: Optional[str] = None


def apply_chain(n: float, stages: List[StageFilter]) -> List[Dict[str, Any]]:
    """Цепочка «стадия → мКРРПЖ → линия → …»: численность после каждого фильтра."""
    out, cur = [], float(n)
    for s in stages:
        if not (0 <= s.share <= 1):
            raise ValueError(f"{s.name}: доля вне 0..1")
        cur *= s.share
        out.append({"stage": s.name, "share": s.share, "n_after": round(cur, 1), "tag": s.tag, "source": s.source, "as_of": s.as_of})
    return out


def cagr_from_series(series: Dict[int, float]) -> Optional[float]:
    """CAGR по ряду год→значение ОДНОГО показателя (≥2 точек, база > 0)."""
    ys = sorted(series)
    if len(ys) < 2:
        return None
    return calc_cagr(series[ys[0]], series[ys[-1]], ys[-1] - ys[0])


def combine_overlapping_groups(sizes: Dict[str, float], pair_overlaps: Optional[Dict[frozenset, float]] = None,
                               triple_overlap: float = 0.0) -> Dict[str, Any]:
    """Объединение пересекающихся подгрупп (например BRCA+ и HRR+) включением–исключением: пересечения не удваивают когорту."""
    pair_overlaps = pair_overlaps or {}
    names = list(sizes)
    if len(names) > 3:
        raise ValueError("поддержано до 3 подгрупп")
    union = sum(sizes.values())
    for a, b in combinations(names, 2):
        union -= pair_overlaps.get(frozenset((a, b)), 0.0)
    if len(names) == 3:
        union += triple_overlap
    if union < max(sizes.values()) - 1e-9:
        raise ValueError("пересечения несовместимы с размерами групп")
    return {"union": round(union, 1), "naive_sum": round(sum(sizes.values()), 1),
            "double_counted_removed": round(sum(sizes.values()) - union, 1)}


def build_flow_and_stock(incident_all: float, prevalent_all: float, flow_stages: List[StageFilter],
                         stock_stages: List[StageFilter]) -> Dict[str, Any]:
    """Поток (новые за год) и контингент (накопленный пул) считаются раздельно; оба идут в CohortParams."""
    f, s = apply_chain(incident_all, flow_stages), apply_chain(prevalent_all, stock_stages)
    return {"flow_cohort": f[-1]["n_after"] if f else incident_all, "flow_chain": f,
            "stock_cohort": s[-1]["n_after"] if s else prevalent_all, "stock_chain": s}


# ───────────── п.14: регионы ─────────────
@dataclass
class RegionParams:
    name: str
    cohort_share: float                      # доля когорты региона (сумма по регионам = 1)
    test_coverage: Optional[float] = None    # региональный охват тестированием (иначе базовый)
    therapy_access: Optional[float] = None
    service_cost_multiplier: float = 1.0     # коэффициент тарифов ОМС/затрат на услуги региона
    tariff_year: Optional[int] = None
    tariff_rub: Optional[float] = None       # тариф региона; не применяется, если не передан
    tariff_source: Optional[str] = None

    def __post_init__(self):
        if self.cohort_share < 0 or self.service_cost_multiplier < 0:
            raise ValueError("доля когорты и множитель затрат не могут быть отрицательными")
        for name in ("test_coverage", "therapy_access"):
            value = getattr(self, name)
            if value is not None and not 0 <= value <= 1:
                raise ValueError(f"{name} должен быть в диапазоне 0..1")
        if self.tariff_year is not None and not 1900 <= self.tariff_year <= 2200:
            raise ValueError("tariff_year должен быть в диапазоне 1900..2200")
        if self.tariff_rub is not None and self.tariff_rub < 0:
            raise ValueError("tariff_rub не может быть отрицательным")


def calc_regional_funnel(base: CohortParams, regions: List[RegionParams]) -> Dict[str, Any]:
    tot = sum(r.cohort_share for r in regions)
    if abs(tot - 1.0) > 1e-6:
        raise ValueError(f"доли регионов должны давать 1, получено {tot}")
    rows, starts = [], 0.0
    for r in regions:
        c = replace(base, cohort_total=base.cohort_total * r.cohort_share,
                    stock_cohort_total=base.stock_cohort_total * r.cohort_share,
                    test_coverage=r.test_coverage if r.test_coverage is not None else base.test_coverage,
                    therapy_access=r.therapy_access if r.therapy_access is not None else base.therapy_access)
        f = calc_patient_funnel(c)
        rows.append({"region": r.name, "tariff_year": r.tariff_year, "tariff_rub": r.tariff_rub,
                     "tariff_source": r.tariff_source, "cohort_total": round(c.cohort_total, 1),
                     "expected_starts": f["expected_starts_exact"], "service_cost_multiplier": r.service_cost_multiplier})
        starts += f["expected_starts_exact"]
    return {"regions": rows, "total_starts": starts, "data_tag": "оценка"}


def calc_regional_budget(regional: Dict[str, Any], regimen: RegimenCostParams, horizon_years: float) -> Dict[str, Any]:
    """Бюджет курса по регионам: препарат — единая цена, услуги (диагностика, мониторинг, НЯ) × коэффициент региона."""
    c = calc_course_cost_per_patient(regimen, horizon_years)
    out, total = [], 0.0
    for r in regional["regions"]:
        service_cost = (c["admin_rub"] + c["other_rub"]) * r["service_cost_multiplier"]
        drug_cost = c["drug_rub"]
        tariff_cost = r.get("tariff_rub")
        if tariff_cost is not None:
            per_pt = tariff_cost
            payer_cost_basis = "tariff_includes_costs"
        else:
            per_pt = drug_cost + service_cost
            payer_cost_basis = "drug_plus_services"
        b = r["expected_starts"] * per_pt
        out.append({"region": r["region"], "cost_per_patient_rub": round(per_pt, 2),
                    "drug_cost_rub": round(drug_cost, 2), "service_cost_rub": round(service_cost, 2),
                    "tariff_rub": tariff_cost, "payer_cost_basis": payer_cost_basis,
                    "tariff_source": r.get("tariff_source"), "budget_rub": round(b, 2)})
        total += b
    return {"by_region": out, "total_budget_rub": round(total, 2)}
