"""Опциональные экономические блоки прототипа: тарифы, регионы, рынок, патенты, маршруты.

Клинические эффекты не рассчитываются здесь. Все внешние источники поступают через явно
переданные записи пользователя; модуль ничего не скачивает и не выдаёт шаблонные данные за факт.
"""
from __future__ import annotations

from dataclasses import asdict
import math
from typing import Any, Dict, List, Optional

from .econ_engine import CohortParams, RegimenCostParams
from .economic_model import calculate_economic_model
from .cohort_model import RegionParams, calc_regional_budget, calc_regional_funnel
from .patent_and_decision import PatentAssessment, ManufacturingAssessment
from .procurement_and_tariffs import (
    ProcurementRecord,
    calc_oms_vmp_layer,
    reconcile_demand_with_shipments,
    summarize_shipments,
)
from .valuation import RouteEconomics, calc_company_valuation


def _validate_year(year: Optional[int], label: str) -> None:
    if year is not None and not 1900 <= int(year) <= 2200:
        raise ValueError(f"{label}: год должен быть в диапазоне 1900..2200")


def _as_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "__dataclass_fields__"):
        return asdict(value)
    raise TypeError("Ожидался объект-словарь")


def summarize_economic_profile(
    *,
    annual_cohort_size: float,
    candidate_revenue_by_year_rub: List[float],
    candidate_id: str = "candidate-demo",
    market_share: float = 0.0,
    access_share: float = 1.0,
    eligible_share: float = 1.0,
    cohort_basis: str = "unfiltered_indication_population",
    candidate_regimen: Optional[Dict[str, Any]] = None,
    comparator_regimen: Optional[Dict[str, Any]] = None,
    candidate_effect: Optional[float] = None,
    comparator_effect: Optional[float] = None,
    effect_unit: str = "QALY",
    annual_price_change: float = 0.0,
    budget_per_patient_year: float = 0.0,
    uptake_years: int = 3,
    forecast_years: int = 5,
    horizon_years: float = 2.0,
    gdp_per_capita_rub: float = 1_350_000,
    target_inn: Optional[str] = None,
    procurement_records: Optional[List[Dict[str, Any]]] = None,
    market_packs_by_year: Optional[Dict[int, float]] = None,
    indication_patient_cycles: Optional[Dict[str, float]] = None,
    packs_per_cycle: float = 1.0,
    oms_vmp: Optional[Dict[str, Any]] = None,
    tariff_year: Optional[int] = None,
    regional_profiles: Optional[List[Dict[str, Any]]] = None,
    regimen_cost: Optional[Any] = None,
    route_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
    phase_pos: Optional[float] = None,
    discount_rate: float = 0.15,
    tax_rate: float = 0.20,
    product_lifetime_years: int = 10,
    launch_year: Optional[int] = None,
    current_year: Optional[int] = None,
    patent_profile: Optional[Dict[str, Any]] = None,
    manufacturing_profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Расчёт включаемых блоков экономики без клинического моделирования.

    Незаполненные источниковые блоки возвращаются как ``not_provided``. Доходы и тарифы
    передаются пользователем/внешней выгрузкой с provenance; никаких автоматических поисков.
    """
    if annual_cohort_size < 0:
        raise ValueError("annual_cohort_size не может быть отрицательным")
    if not all(math.isfinite(float(v)) for v in [annual_cohort_size, horizon_years, discount_rate, tax_rate]):
        raise ValueError("Числовые экономические параметры должны быть конечными")
    if horizon_years <= 0 or discount_rate < 0 or not 0 <= tax_rate <= 1:
        raise ValueError("Проверьте горизонт, ставку дисконтирования и налоговую ставку")
    _validate_year(tariff_year, "tariff_year")
    _validate_year(launch_year, "launch_year")
    _validate_year(current_year, "current_year")

    out: Dict[str, Any] = {
        "candidate_id": candidate_id,
        "annual_cohort_size": annual_cohort_size,
        "deterministic_model": {"status": "not_provided"},
        "economic_scope": {"clinical_model_changed": False, "data_tag": "оценка/входные данные"},
        "procurement": {"status": "not_provided", "note": "Загрузите выгрузку «Курсор»/ЕИС; контракты и отгрузки анализируются отдельно."},
        "oms_vmp": {"status": "not_provided", "note": "Требуется тариф и год действия из подтверждённого источника."},
        "patent": {"status": "not_provided", "note": "Требуется результат поиска Роспатент/ЕАПВ; автоматический FTO не заявляется."},
        "manufacturing": {"status": "not_provided", "note": "Требуется оценка АФС/ГЛФ, CAPEX, трансфера и цепочки поставок."},
        "company_routes": {"status": "not_provided"},
        "regions": {"status": "not_provided"},
    }

    if candidate_regimen is not None and comparator_regimen is not None and candidate_effect is not None and comparator_effect is not None:
        out["deterministic_model"] = calculate_economic_model(
            annual_cohort_size=annual_cohort_size,
            market_share=market_share,
            access_share=access_share,
            eligible_share=eligible_share,
            cohort_basis=cohort_basis,
            candidate_regimen=candidate_regimen,
            comparator_regimen=comparator_regimen,
            candidate_effect=candidate_effect,
            comparator_effect=comparator_effect,
            effect_unit=effect_unit,
            horizon_years=horizon_years,
            forecast_years=forecast_years,
            uptake_years=uptake_years,
            annual_price_change=annual_price_change,
            budget_per_patient_year=budget_per_patient_year,
            gdp_per_capita_rub=gdp_per_capita_rub,
        )

    if procurement_records is not None:
        if not target_inn:
            raise ValueError("target_inn обязателен при передаче procurement_records")
        records = [ProcurementRecord(**_as_dict(r)) for r in procurement_records]
        out["procurement"] = summarize_shipments(records, target_inn)
        if market_packs_by_year:
            if out["procurement"].get("error"):
                out["market_reconciliation"] = {"status": "not_calculated", "reason": out["procurement"]["error"]}
            else:
                out["market_reconciliation"] = reconcile_demand_with_shipments(
                    {int(k): float(v) for k, v in market_packs_by_year.items()},
                    out["procurement"], indication_patient_cycles=indication_patient_cycles,
                    packs_per_cycle=packs_per_cycle,
                )

    if oms_vmp is not None:
        cfg = dict(oms_vmp)
        required = {"include_drug_in_ksg", "drug_cost_rub", "ksg_or_vmp_tariff_rub"}
        missing = required - cfg.keys()
        if missing:
            raise ValueError(f"Для OMS/VMP не заданы поля: {', '.join(sorted(missing))}")
        cfg.setdefault("brca_ngs_test_rub", 0.0)
        cfg.setdefault("radiation_or_surgery_rub", 0.0)
        out["oms_vmp"] = {**calc_oms_vmp_layer(**cfg), "tariff_year": tariff_year,
                          "data_tag": "входные данные"}

    if regional_profiles is not None:
        if regimen_cost is None:
            raise ValueError("regimen_cost обязателен для расчёта регионального бюджета")
        profiles = [RegionParams(**_as_dict(r)) for r in regional_profiles]
        base = CohortParams(cohort_total=annual_cohort_size, test_coverage=1.0, mutation_rate=1.0,
                            clinical_eligibility=1.0, therapy_access=1.0, market_share=1.0,
                            stock_cohort_total=0.0)
        funnel = calc_regional_funnel(base, profiles)
        normalized_regimen = regimen_cost
        if isinstance(regimen_cost, dict):
            normalized_regimen = RegimenCostParams(**regimen_cost)
        elif not isinstance(regimen_cost, RegimenCostParams):
            raise TypeError("regimen_cost должен быть RegimenCostParams или словарём его полей")
        budget = calc_regional_budget(funnel, normalized_regimen, horizon_years)
        out["regions"] = {"funnel": funnel, "budget": budget}

    patent = patent_profile or {}
    if patent:
        out["patent"] = {"status": "provided_for_review", "assessment": patent,
                         "sources_required": ["Роспатент", "ЕАПВ"], "data_tag": "входные данные; не независимая проверка"}
    manufacturing = manufacturing_profile or {}
    if manufacturing:
        out["manufacturing"] = {"status": "provided_for_review", "assessment": manufacturing,
                                "data_tag": "входные данные; требуется подтверждение производства"}

    if route_profiles is not None:
        if launch_year is None or current_year is None:
            raise ValueError("launch_year и current_year обязательны для оценки маршрутов")
        if not route_profiles:
            out["company_routes"] = {"status": "not_provided", "reason": "Список маршрутов пуст."}
        routes = {}
        phase_rank = 2
        for route_name, supplied in route_profiles.items():
            profile = dict(supplied)
            profile.setdefault("route", route_name)
            profile.setdefault("discount_rate", discount_rate)
            profile.setdefault("tax_rate", tax_rate)
            profile.setdefault("product_lifetime_years", product_lifetime_years)
            economics = RouteEconomics(**profile)
            routes[route_name] = calc_company_valuation(
                candidate_revenue_by_year_rub, launch_year, current_year, phase_rank,
                economics, pos=phase_pos,
            )
        out["company_routes"] = {"status": "calculated", "routes": routes,
                                 "best_route": max(routes, key=lambda k: routes[k]["rnpv_rub"]) if routes else None,
                                 "data_tag": "оценка по входным допущениям"}
    return out


def build_patent_assessment(profile: Dict[str, Any]) -> PatentAssessment:
    """Конвертирует заполненную карточку патента; данные не проверяются в реестрах автоматически."""
    return PatentAssessment(**profile)


def build_manufacturing_assessment(profile: Dict[str, Any]) -> ManufacturingAssessment:
    """Конвертирует заполненную оценку производства; это не аудит площадки."""
    return ManufacturingAssessment(**profile)
