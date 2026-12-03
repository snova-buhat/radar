"""Экономический пересчёт на готовых входах: пациенты, упаковки, CER/ICER, LTV и сценарии.

Никаких клинических данных модуль не выводит и не оценивает. Параметры эффекта являются
входными данными, предоставленными владельцем профиля. Все суммы — рубли.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from .econ_engine import EfficacyParams, RegimenCostParams, calc_course_cost_per_patient, calc_cer_icer


def _finite(name: str, value: float, *, minimum: Optional[float] = None, maximum: Optional[float] = None) -> float:
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{name} должен быть конечным числом")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} должен быть >= {minimum}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} должен быть <= {maximum}")
    return value


def _regimen(raw: Dict[str, Any]) -> RegimenCostParams:
    return RegimenCostParams(**raw)


def calculate_economic_model(
    *,
    annual_cohort_size: float,
    market_share: float,
    access_share: float,
    eligible_share: float,
    candidate_regimen: Dict[str, Any],
    comparator_regimen: Dict[str, Any],
    candidate_effect: float,
    comparator_effect: float,
    effect_unit: str = "QALY",
    horizon_years: float = 2.0,
    forecast_years: int = 5,
    uptake_years: int = 3,
    annual_price_change: float = 0.0,
    budget_per_patient_year: float = 0.0,
    gdp_per_capita_rub: float = 1_350_000,
) -> Dict[str, Any]:
    """Детерминированная модель с тремя прозрачными сценариями.

    annual_price_change применяется к цене кандидата по годам. Сценарии low/base/high
    варьируют проникновение (0.75/1/1.25 от базы, ограничено 0..1); это технические
    диапазоны-примеры, а не рыночные прогнозы. Перед защитой их следует заменить обоснованными.
    """
    cohort_n = _finite("annual_cohort_size", annual_cohort_size, minimum=0)
    market = _finite("market_share", market_share, minimum=0, maximum=1)
    access = _finite("access_share", access_share, minimum=0, maximum=1)
    eligible = _finite("eligible_share", eligible_share, minimum=0, maximum=1)
    horizon = _finite("horizon_years", horizon_years, minimum=0.000001)
    budget = _finite("budget_per_patient_year", budget_per_patient_year, minimum=0)
    if not isinstance(forecast_years, int) or isinstance(forecast_years, bool) or not isinstance(uptake_years, int) or isinstance(uptake_years, bool):
        raise ValueError("forecast_years и uptake_years должны быть целыми числами")
    gdp = _finite("gdp_per_capita_rub", gdp_per_capita_rub, minimum=0.000001)
    price_change = _finite("annual_price_change", annual_price_change, minimum=-0.99)
    if forecast_years < 1 or uptake_years < 1:
        raise ValueError("forecast_years и uptake_years должны быть >= 1")
    if effect_unit not in {"QALY", "LY", "ORR"}:
        raise ValueError("effect_unit должен быть QALY, LY или ORR")

    candidate = _regimen(candidate_regimen)
    comparator = _regimen(comparator_regimen)
    if candidate.curve_type != "TTD" and not candidate.allow_pfs_proxy:
        raise ValueError("Экономический расчёт числа циклов требует TTD; для PFS включите явное proxy-допущение")
    cand_eff = EfficacyParams(_finite("candidate_effect", candidate_effect, minimum=0.000001), effect_unit, horizon)
    comp_eff = EfficacyParams(_finite("comparator_effect", comparator_effect, minimum=0.000001), effect_unit, horizon)
    cand_cost = calc_course_cost_per_patient(candidate, horizon)["total_rub"]
    comp_cost = calc_course_cost_per_patient(comparator, horizon)["total_rub"]
    cea = calc_cer_icer(cand_cost, cand_eff, comp_cost, comp_eff, gdp)

    scenarios: Dict[str, Any] = {}
    for name, penetration_factor in (("low", 0.75), ("base", 1.0), ("high", 1.25)):
        effective_share = min(1.0, market * penetration_factor)
        patients_year = cohort_n * eligible * access * effective_share
        cycles_per_patient = sum(candidate.survival_curve) if candidate.survival_curve else 0.0
        packs_per_cycle = candidate.dose_per_cycle_mg / candidate.pack_strength_mg
        if candidate.vial_sharing:
            packs_per_cycle *= (1.0 + candidate.residual_wastage_pct)
        else:
            packs_per_cycle = math.ceil(packs_per_cycle)
        packs_per_patient = cycles_per_patient * packs_per_cycle
        packs_year = patients_year * packs_per_patient
        yearly_rows = []
        cumulative_company_revenue = 0.0
        cumulative_payer_budget = 0.0
        for year in range(1, forecast_years + 1):
            uptake = min(1.0, year / uptake_years)
            price = candidate.contract_price_rub * ((1 + price_change) ** (year - 1))
            company_revenue = patients_year * uptake * packs_per_patient * price
            payer_budget = patients_year * uptake * cand_cost + patients_year * uptake * budget
            cumulative_company_revenue += company_revenue
            cumulative_payer_budget += payer_budget
            yearly_rows.append({
                "year": year,
                "patients": round(patients_year * uptake, 2),
                "packs": round(packs_year * uptake, 2),
                "candidate_price_per_pack_rub": round(price, 2),
                "company_revenue_rub": round(company_revenue, 2),
                "payer_budget_rub": round(payer_budget, 2),
                "cumulative_company_revenue_rub": round(cumulative_company_revenue, 2),
                "cumulative_payer_budget_rub": round(cumulative_payer_budget, 2),
            })
        peak = max((row["company_revenue_rub"] for row in yearly_rows), default=0.0)
        scenarios[name] = {
            "assumptions": {"penetration_factor": penetration_factor, "effective_market_share": effective_share,
                            "tag": "оценка; замените утверждёнными диапазонами"},
            "patients_per_year_at_full_uptake": round(patients_year, 2),
            "packs_per_patient_course": round(packs_per_patient, 4),
            "packs_per_year_at_full_uptake": round(packs_year, 2),
            "course_cost_candidate_per_patient_rub": round(cand_cost, 2),
            "course_cost_comparator_per_patient_rub": round(comp_cost, 2),
            "cer_icer": cea,
            "ltv_company_gross_rub": round(cumulative_company_revenue, 2),
            "ltv_payer_budget_rub": round(cumulative_payer_budget, 2),
            "peak_annual_revenue_rub": round(peak, 2),
            "years": yearly_rows,
        }
    return {
        "model": "deterministic_economics_only",
        "clinical_model_changed": False,
        "data_labels": {"observed": "источник и дата обязательны", "estimate": "явное допущение", "missing": "not_provided"},
        "scenarios": scenarios,
        "formula_notes": {
            "patients": "annual_cohort_size × eligible_share × access_share × market_share × uptake",
            "packs": "patients × sum(TTD persistence by cycle) × dose_per_cycle / pack_strength",
            "company_revenue": "patients × packs_per_patient × candidate pack price; без маржи/НДС компании, если их не передали в net price",
            "payer_budget": "patients × course cost + optional budget_per_patient_year; поле добавляет дополнительную статью бюджета, не тариф ОМС/ВМП",
            "ltv": "сумма годовой выручки или бюджета за forecast_years без дисконтирования; для rNPV используйте valuation module",
            "icer": "incremental cost / incremental effect из предоставленных эффектов; это не оценка клинических эффектов",
        },
    }
