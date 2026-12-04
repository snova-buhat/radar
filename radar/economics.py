"""Вторая независимая ось: экономическая оценка кандидата.

Модуль не использует клинический балл и не меняет его. Экономический балл считается
только из экономических входов профиля (когорта, цена, эффект, бюджет, rNPV, патенты).
Нет профиля — статус `not_assessed`, а не ноль и не догадка.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .config import DATA, OUT
from .econ.econ_engine import (
    CohortParams,
    EfficacyParams,
    RegimenCostParams,
    build_curve_from_median,
    calc_course_cost_per_patient,
    run_three_scenarios,
)
from .econ.valuation import RouteEconomics, calc_company_valuation

PROFILES = DATA / "economics" / "profiles.json"
OUT_FILE = OUT / "economics.json"

# Веса фиксированы и не зависят от клинической оси.
WEIGHTS = {
    "wtp_headroom": 0.25,
    "market_potential": 0.20,
    "payer_affordability": 0.15,
    "route_value": 0.20,
    "price_room": 0.10,
    "patent_window": 0.10,
}

REFERENCE_PEAK_REVENUE_RUB = 3_000_000_000
MIN_COMPONENTS = 3


class ProfileError(ValueError):
    pass


def _require(profile: dict[str, Any], key: str) -> Any:
    value = profile.get(key)
    if value in (None, "", []):
        raise ProfileError(f"В профиле отсутствует обязательное поле «{key}»")
    return value


def _regimen(raw: dict[str, Any], label: str) -> RegimenCostParams:
    data = dict(raw)
    for key in ("name", "dose_per_cycle_mg", "pack_strength_mg", "cycle_length_days", "contract_price_rub"):
        if data.get(key) in (None, ""):
            raise ProfileError(f"{label}: не задано поле «{key}»")
    if not data.get("survival_curve"):
        median = data.pop("curve_median_months", None)
        cycles = int(data.pop("curve_cycles", 24))
        if not median:
            raise ProfileError(f"{label}: нужна survival_curve или curve_median_months")
        data["survival_curve"] = build_curve_from_median(
            float(median), int(data["cycle_length_days"]), cycles
        )
    else:
        data.pop("curve_median_months", None)
        data.pop("curve_cycles", None)
    return RegimenCostParams(**data)


def _cohort(raw: dict[str, Any]) -> CohortParams:
    for key in ("cohort_total", "test_coverage", "mutation_rate", "clinical_eligibility", "therapy_access", "market_share"):
        if raw.get(key) in (None, ""):
            raise ProfileError(f"cohort: не задано поле «{key}»")
    return CohortParams(**raw)


def _effect(raw: dict[str, Any], horizon: float, unit: str) -> tuple[EfficacyParams, EfficacyParams]:
    cand = raw.get("candidate")
    comp = raw.get("comparator")
    if cand in (None, "") or comp in (None, ""):
        raise ProfileError("effect: нужны candidate и comparator")
    return (
        EfficacyParams(float(cand), unit, horizon),
        EfficacyParams(float(comp), unit, horizon),
    )


PRICE_BY_MODALITY = {
    "small_molecule": 40000,
    "biologic": 150000,
    "vaccine": 30000,
    "oligonucleotide": 300000,
    "cell_therapy": 600000,
    "gene_therapy": 1200000,
    "other": 80000,
}

MONTHS_BY_PHASE = {"e1": 3, "1": 4, "1/2": 6, "2": 9, "2/3": 12, "3": 15, "n/a": 3}
PHASE_RANK = {"n/a": 1, "e1": 1, "1": 1, "1/2": 2, "2": 2, "2/3": 3, "3": 3, "4": 4}


def _screening_profile(row: dict[str, Any], condition_counts: dict[str, int] | None = None) -> dict[str, Any]:
    """Профиль-скрининг для молекулы без реальных цены и эффекта.

    Это допущение, а не факт: цена по модальности, эффект по фазе, когорта по
    направлению. Нужен, чтобы вторая ось не была пустой; заменяется полным профилем.
    """
    seed = json.loads((DATA / "market_seed.json").read_text(encoding="utf-8"))
    area = row.get("therapeutic_area") or "other"
    area_seed = (seed.get("areas") or {}).get(area) or (seed.get("areas") or {}).get("other", {})
    defaults = seed.get("defaults", {})
    price = PRICE_BY_MODALITY.get(row.get("modality"), PRICE_BY_MODALITY["other"])
    months = MONTHS_BY_PHASE.get(row.get("max_phase"), 6)
    conditions = [str(c).strip().lower() for c in (row.get("conditions") or []) if str(c).strip()]
    competitors = max((condition_counts or {}).get(c, 0) for c in conditions) if conditions else 0
    base_share = defaults.get("share", 0.2)
    share = base_share / (1 + math.log1p(competitors))
    return {
        "molecule_id": row["molecule_id"],
        "name": row.get("display_name"),
        "condition": area,
        "screening": True,
        "cohort": {
            "cohort_total": area_seed.get("patients") or 250000,
            "test_coverage": 1.0,
            "mutation_rate": 1.0,
            "clinical_eligibility": area_seed.get("eligible_fraction") or 0.1,
            "therapy_access": defaults.get("access_rate", 0.6),
            "market_share": round(share, 4),
            "stock_cohort_total": 0.0,
        },
        "candidate": {
            "name": row.get("display_name"),
            "dose_per_cycle_mg": 1,
            "pack_strength_mg": 1,
            "cycle_length_days": 28,
            "contract_price_rub": price,
            "curve_median_months": months,
            "curve_cycles": max(3, months),
            "admin_monitoring_per_cycle_rub": 0,
        },
        "comparator": {
            "name": "сравнение (скрининг)",
            "dose_per_cycle_mg": 1,
            "pack_strength_mg": 1,
            "cycle_length_days": 28,
            "contract_price_rub": round(price * 0.6),
            "curve_median_months": max(2, months * 0.6),
            "curve_cycles": max(2, int(months * 0.6)),
            "admin_monitoring_per_cycle_rub": 0,
        },
        "effect": {
            "candidate": round(months / 12, 3),
            "comparator": round(max(2, months * 0.6) / 12, 3),
            "unit": "LY",
            "horizon_years": 2.0,
        },
        "gdp_per_capita_rub": 1350000,
        "wtp_per_unit_rub": 4050000,
        "forecast_years": 5,
        "launch_year": datetime.now().year + 2,
        "current_year": datetime.now().year,
        "phase_rank": PHASE_RANK.get(row.get("max_phase"), 1),
        "patent_clear_year": None,
        "provenance": {
            "mode": "screening",
            "cohort": "оценка по направлению из market_seed",
            "price": "допущение по модальности, не прайс-лист",
            "effect": "допущение по фазе, не результат КИ",
        },
        "caveats": [
            "Скрининговый профиль: цена и эффект — допущения по модальности и фазе.",
            "Для решения заменить реальной ценой и эффектом из КИ.",
        ],
    }


def assess(profile: dict[str, Any]) -> dict[str, Any]:
    """Считает экономику профиля. Любая ошибка входов — явный отказ, не догадка."""
    name = profile.get("name") or profile.get("molecule_id") or "кандидат"
    cohort = _cohort(_require(profile, "cohort"))
    candidate = _regimen(_require(profile, "candidate"), f"{name}.candidate")
    comparator = _regimen(_require(profile, "comparator"), f"{name}.comparator")

    effect_cfg = _require(profile, "effect")
    horizon = float(effect_cfg.get("horizon_years", 2.0))
    unit = str(effect_cfg.get("unit", "QALY")).upper()
    new_eff, comp_eff = _effect(effect_cfg, horizon, unit)

    years = int(profile.get("forecast_years", 5))
    gdp = float(profile.get("gdp_per_capita_rub", 1_350_000))
    scenarios = run_three_scenarios(
        cohort,
        candidate,
        new_eff,
        comp_regimen=comparator,
        comp_eff=comp_eff,
        launch_month=int(profile.get("launch_month", 1)),
        gdp_per_capita_rub=gdp,
        years=years,
    )
    base = scenarios["base"]
    econ = base["economics"]
    cea = base["cea"]
    revenue_by_year = [row["company_revenue_rub"] for row in econ["years"]]

    routes: dict[str, Any] = {}
    route_profiles = profile.get("routes") or {}
    launch_year = int(profile.get("launch_year", datetime.now().year + 2))
    current_year = int(profile.get("current_year", datetime.now().year))
    phase_rank = int(profile.get("phase_rank", 3))
    for route_name, raw in route_profiles.items():
        cfg = dict(raw)
        cfg.setdefault("route", route_name)
        routes[route_name] = calc_company_valuation(
            revenue_by_year,
            launch_year,
            current_year,
            phase_rank,
            RouteEconomics(**cfg),
            pos=profile.get("pos"),
        )
    best_route = max(routes, key=lambda k: routes[k]["rnpv_rub"]) if routes else None

    wtp = float(profile.get("wtp_per_unit_rub") or 3 * gdp)

    # Пороговая цена для любой единицы эффекта: стоимость линейна по цене упаковки.
    max_price = cea.get("max_contract_price_at_3x_gdp_rub")
    if max_price is None and candidate.contract_price_rub > 0 and (cea.get("delta_effect") or 0) > 0:
        course = calc_course_cost_per_patient(candidate, horizon)
        k = course["drug_rub"] / candidate.contract_price_rub
        if k > 0:
            delta0 = cea["delta_cost_rub"] - k * candidate.contract_price_rub
            max_price = max(0.0, (wtp * cea["delta_effect"] - delta0) / k)

    patent_clear = profile.get("patent_clear_year")
    budget_first = base["budget_impact_by_year_rub"][0] if base["budget_impact_by_year_rub"] else None

    return {
        "status": "assessed",
        "mode": "screening" if profile.get("screening") else "full",
        "name": name,
        "molecule_id": profile.get("molecule_id"),
        "condition": profile.get("condition"),
        "as_of": profile.get("as_of") or datetime.now(timezone.utc).date().isoformat(),
        "inputs": {
            "cohort_patients_year": cohort.cohort_total,
            "market_share": cohort.market_share,
            "therapy_access": cohort.therapy_access,
            "effect_unit": unit,
            "horizon_years": horizon,
            "gdp_per_capita_rub": gdp,
            "wtp_per_unit_rub": wtp,
            "launch_year": launch_year,
        },
        "funnel": base["funnel"],
        "economics": {
            "peak_revenue_rub": econ["peak_company_revenue_rub"],
            "revenue_year1_rub": econ["company_revenue_year_rub"],
            "payer_budget_year1_rub": econ["payer_budget_year_rub"],
            "ltv_per_patient_rub": econ["ltv_per_patient_rub"],
            "budget_impact_rub": budget_first,
            "patients_year": base["funnel"]["expected_starts_exact"],
            "packs_year": econ["packs_year"],
        },
        "current_price_rub": candidate.contract_price_rub,
        "cea": {
            "icer_rub": cea["icer_rub"],
            "icer_note": cea["icer_note"],
            "delta_cost_rub": cea["delta_cost_rub"],
            "delta_effect": cea["delta_effect"],
            "max_price_at_wtp_rub": max_price,
            "within_wtp": cea["within_3x_gdp_threshold"],
        },
        "routes": routes,
        "best_route": best_route,
        "rnpv_rub": routes[best_route]["rnpv_rub"] if best_route else None,
        "patent_clear_year": patent_clear,
        "scenarios": {k: {"peak_revenue_rub": v["economics"]["peak_company_revenue_rub"],
                          "icer_rub": v["cea"]["icer_rub"]} for k, v in scenarios.items()},
        "provenance": profile.get("provenance", {}),
        "caveats": profile.get("caveats", []),
    }


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def economic_score(assessed: dict[str, Any]) -> dict[str, Any]:
    """0–100 по шести прозрачным компонентам. Клинический балл не участвует."""
    cea = assessed["cea"]
    econ = assessed["economics"]
    wtp = assessed["inputs"]["wtp_per_unit_rub"]
    launch = assessed["inputs"]["launch_year"]
    components: dict[str, Any] = {}

    icer = cea.get("icer_rub")
    if icer is None:
        components["wtp_headroom"] = None
    elif icer <= 0:
        components["wtp_headroom"] = {"value": 1.0, "rationale": "доминирующая экономика: дешевле и эффективнее"}
    elif icer <= wtp:
        components["wtp_headroom"] = {
            "value": round(1 - 0.5 * (icer / wtp), 3),
            "rationale": f"ICER {icer / 1e6:.1f} млн ₽ ниже порога {wtp / 1e6:.1f} млн",
        }
    else:
        components["wtp_headroom"] = {
            "value": round(_clamp(1 - (icer / wtp - 1) / 2), 3),
            "rationale": f"ICER {icer / 1e6:.1f} млн ₽ выше порога {wtp / 1e6:.1f} млн",
        }

    peak = econ.get("peak_revenue_rub") or 0
    components["market_potential"] = {
        "value": round(_clamp((peak / REFERENCE_PEAK_REVENUE_RUB) ** 0.5), 3),
        "rationale": f"пиковая выручка {peak / 1e9:.2f} млрд ₽ против ориентира "
                     f"{REFERENCE_PEAK_REVENUE_RUB / 1e9:.0f} млрд",
    }

    patients = econ.get("patients_year") or 0
    budget = econ.get("budget_impact_rub") or 0
    if patients > 0:
        per_patient = budget / patients
        ratio = per_patient / (3 * assessed["inputs"]["gdp_per_capita_rub"])
        components["payer_affordability"] = {
            "value": round(_clamp(1 / (1 + ratio)), 3),
            "rationale": f"бюджетный эффект {per_patient / 1e6:.1f} млн ₽ на пациента",
        }
    else:
        components["payer_affordability"] = None

    rnpv = assessed.get("rnpv_rub")
    if rnpv is None:
        components["route_value"] = None
    else:
        components["route_value"] = {
            "value": round(_clamp(rnpv / (0.5 * max(1.0, peak))), 3) if rnpv > 0 else 0.0,
            "rationale": f"rNPV лучшего маршрута ({assessed.get('best_route')}) {rnpv / 1e6:.1f} млн ₽",
        }

    max_price = cea.get("max_price_at_wtp_rub")
    current_price = assessed.get("current_price_rub")
    if max_price and current_price:
        ratio = max_price / current_price
        components["price_room"] = {
            "value": round(_clamp((ratio - 0.8) / 0.7), 3),
            "rationale": f"пороговая цена {max_price / 1e3:.0f} тыс. ₽ против текущей {current_price / 1e3:.0f} тыс.",
        }
    else:
        components["price_room"] = None

    patent = assessed.get("patent_clear_year")
    if patent:
        years = max(0, int(patent) - launch)
        components["patent_window"] = {
            "value": round(_clamp(years / 10), 3),
            "rationale": f"патентное окно {years} лет от запуска",
        }
    else:
        components["patent_window"] = None

    available = {k: v for k, v in components.items() if v is not None}
    if len(available) < MIN_COMPONENTS:
        return {
            "status": "insufficient",
            "score": None,
            "components": components,
            "reason": f"доступно компонент: {len(available)} из {len(WEIGHTS)}, нужно ≥{MIN_COMPONENTS}",
        }

    total_weight = sum(WEIGHTS[k] for k in available)
    score = 100 * sum(WEIGHTS[k] * v["value"] for k, v in available.items()) / total_weight
    discount = 1.0
    if assessed.get("mode") == "screening":
        discount = 0.7
        score *= discount
    return {
        "status": "scored",
        "score": round(score, 1),
        "components": components,
        "weights_applied": {k: WEIGHTS[k] for k in available},
        "screening_discount": discount,
        "formula": "score = 100 × Σ(wᵢ·vᵢ) / Σ(wᵢ), только доступные компоненты",
    }


def demo_economics(scored: dict, assessed: dict) -> dict:
    """Keep the requested demo score, with explicit scenario provenance."""
    is_demo = assessed.get('mode') == 'screening' or 'assumption' in json.dumps(assessed.get('provenance', {})).lower()
    return {**scored, 'is_demo': is_demo,
            'scenario_score': scored.get('score') if is_demo else None,
            'reason': 'Демо/сценарная экономика по допущениям; не подтверждённая коммерческая оценка' if is_demo else ''}


def quadrant(science: float | None, econ: float | None) -> str:
    if econ is None:
        return "econ_not_assessed"
    if science is None:
        return "science_not_assessed"
    if science >= 60 and econ >= 60:
        return "priority"
    if science >= 60:
        return "science_only"
    if econ >= 60:
        return "economics_only"
    return "low_both"


def _science_index(slice_id: str | None = None) -> dict[str, dict[str, Any]]:
    """Клинический балл и вердикт — только для отображения, в экономику не попадают."""
    path = OUT / "clinical.json"
    verdicts = {}
    if path.exists():
        for row in json.loads(path.read_text(encoding="utf-8")):
            verdicts[row["molecule_id"]] = row.get("verdict")

    slices_path = OUT / "slices.json"
    if not slices_path.exists():
        return {}
    slices = json.loads(slices_path.read_text(encoding="utf-8"))
    chosen = next((s for s in slices if (s.get("slice_id") or s.get("id")) == slice_id), None) or slices[-1]
    sid = chosen.get("slice_id") or chosen.get("id")
    molecules_path = DATA / "clean" / sid / "molecules.csv"
    if not molecules_path.exists():
        return {}
    import pandas as pd

    df = pd.read_csv(molecules_path)
    out = {}
    for row in df.to_dict(orient="records"):
        score=row.get("score")
        out[row["molecule_id"]] = {
            "score": None if score is None or pd.isna(score) else float(score),
            "phase": row.get("max_phase"),
            "area": row.get("therapeutic_area"),
            "name": row.get("display_name"),
            "verdict": verdicts.get(row["molecule_id"]),
        }
    return out


def build_all(
    profiles_path: Path | None = None, slice_id: str | None = None, top_n: int = 60
) -> dict[str, Any]:
    path = profiles_path or PROFILES
    profiles = []
    if path.exists():
        payload = json.loads(path.read_text(encoding="utf-8"))
        profiles = payload.get("profiles", payload if isinstance(payload, list) else [])

    science = _science_index(slice_id)
    from . import ondemand

    catalog = {row["molecule_id"]: row for row in ondemand.catalog(slice_id)}
    science={mid:value for mid,value in science.items() if mid in catalog}
    condition_counts: dict[str, int] = {}
    for row in catalog.values():
        for condition in row.get("conditions") or []:
            key = str(condition).strip().lower()
            if key:
                condition_counts[key] = condition_counts.get(key, 0) + 1
    by_id = {p.get("molecule_id"): p for p in profiles if p.get("molecule_id")}

    feed_ids: set[str] = set()
    feed_path = OUT / "feed.json"
    if feed_path.exists():
        feed_ids = {m["molecule_id"] for m in json.loads(feed_path.read_text(encoding="utf-8"))}
    ranked_ids = [
        mid for mid, _ in sorted(science.items(), key=lambda kv: (kv[1].get("score") is None, -(kv[1].get("score") or 0), kv[0]))[:top_n]
    ]
    selected = set(feed_ids) | set(by_id) | set(ranked_ids)
    rows = []

    for molecule_id in selected:
        sci = science.get(molecule_id) or {
            "score": None, "phase": None, "area": None, "name": None, "verdict": None
        }
        profile = by_id.get(molecule_id)
        if profile is None:
            catalog_row = catalog.get(molecule_id)
            if catalog_row is None:
                continue
            profile = _screening_profile(catalog_row, condition_counts)
        try:
            assessed = assess(profile)
        except (ProfileError, ValueError) as exc:
            rows.append({
                "molecule_id": molecule_id,
                "name": profile.get("name") or sci.get("name"),
                "science": sci,
                "economics": {"status": "invalid", "score": None, "reason": str(exc)},
                "quadrant": "econ_not_assessed",
            })
            continue
        scored = economic_score(assessed)
        scored = demo_economics(scored, assessed)
        row = {
            "molecule_id": molecule_id,
            "name": profile.get("name") or sci.get("name"),
            "condition": assessed.get("condition"),
            "science": sci,
            "economics": {
                **scored,
                "mode": assessed.get("mode"),
                "peak_revenue_rub": assessed["economics"]["peak_revenue_rub"],
                "icer_rub": assessed["cea"]["icer_rub"],
                "budget_impact_rub": assessed["economics"]["budget_impact_rub"],
                "rnpv_rub": assessed.get("rnpv_rub"),
                "best_route": assessed.get("best_route"),
                "ltv_per_patient_rub": assessed["economics"]["ltv_per_patient_rub"],
                "patients_year": assessed["economics"]["patients_year"],
            },
            "quadrant": quadrant(sci.get("score"), scored.get("score")),
            "provenance": assessed.get("provenance", {}),
            "caveats": assessed.get("caveats", []),
        }
        rows.append(row)

    rows.sort(key=lambda r: (r["economics"].get("score") is None, -(r["economics"].get("score") or 0),r['molecule_id']))
    summary = {
        "assessed": sum(r["economics"].get("status") == "scored" for r in rows),
        "not_assessed": sum(r["economics"].get("status") in {"not_assessed","scenario_only"} for r in rows),
        "scenario_only": sum(r['economics'].get('status')=='scenario_only' for r in rows),
        "demo_assessed": sum(bool(r['economics'].get('is_demo')) and r['economics'].get('score') is not None for r in rows),
        "invalid": sum(r["economics"].get("status") == "invalid" for r in rows),
        "by_quadrant": {q: sum(r["quadrant"] == q for r in rows) for q in
                        ("priority", "science_only", "economics_only", "low_both",
                         "econ_not_assessed", "science_not_assessed")},
    }
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_profiles": str(path.relative_to(DATA.parent)) if path.exists() else "нет файла",
        "weights": WEIGHTS,
        "reference_peak_revenue_rub": REFERENCE_PEAK_REVENUE_RUB,
        "note": "Экономическая ось независима от клинического балла: он передаётся только для отображения.",
        "summary": summary,
        "rows": rows,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return payload


def load() -> dict[str, Any] | None:
    if not OUT_FILE.exists():
        return None
    return json.loads(OUT_FILE.read_text(encoding="utf-8"))
