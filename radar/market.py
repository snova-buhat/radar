"""Модель годовой потребности и выручки в РФ.

Формула намеренно простая и редактируемая:
пациенты × доля подходящих × доступ × доля назначений × месяцы × упаковки × цена.
Все входы — именованные допущения с источником и датой; сценарии меняют три
параметра (доступ, доля назначений, цена).
"""

from __future__ import annotations

import math
from typing import Any

REQUIRED = [
    "population_patients",
    "eligible_fraction",
    "access_rate",
    "share",
    "months",
    "packs_per_month",
    "price_per_pack_rub",
]


def defaults_for(area: str, seed: dict[str, Any]) -> dict[str, Any]:
    area_seed = (seed.get("areas") or {}).get(area, {})
    base = seed.get("defaults", {})
    return {
        "population_patients": area_seed.get("patients"),
        "eligible_fraction": area_seed.get("eligible_fraction"),
        "access_rate": base.get("access_rate"),
        "share": base.get("share"),
        "months": base.get("months"),
        "packs_per_month": base.get("packs_per_month"),
        "price_per_pack_rub": base.get("price_per_pack_rub"),
        "launch_year": base.get("launch_year"),
    }


def compute(assumptions: dict[str, Any], multipliers: dict[str, Any]) -> dict[str, Any]:
    missing = [k for k in REQUIRED if assumptions.get(k) is None]
    if missing:
        return {"ok": False, "missing": missing, "formula": FORMULA, "scenarios": {}}

    population = float(assumptions["population_patients"])
    eligible = float(assumptions["eligible_fraction"])
    for name in REQUIRED:
        value = float(assumptions[name])
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} должен быть конечным и неотрицательным")
    for name in ("eligible_fraction", "access_rate", "share"):
        value = float(assumptions[name])
        if value > 1:
            raise ValueError(f"{name} должен быть в диапазоне 0..1")
    if not isinstance(multipliers, dict):
        raise ValueError("multipliers должен быть объектом сценариев")
    cohort = population * eligible
    scenarios: dict[str, Any] = {}

    for name, mult in multipliers.items():
        access = min(1.0, float(assumptions["access_rate"]) * mult["access_rate"])
        share = min(1.0, float(assumptions["share"]) * mult["share"])
        price = float(assumptions["price_per_pack_rub"]) * mult["price"]
        if not all(math.isfinite(float(v)) and float(v) >= 0 for v in (access, share, price)):
            raise ValueError(f"Сценарий {name}: параметры должны быть конечными и неотрицательными")
        if access > 1 or share > 1:
            raise ValueError(f"Сценарий {name}: access_rate и share должны быть не выше 1")
        treated = cohort * access * share
        packs = treated * float(assumptions["months"]) * float(assumptions["packs_per_month"])
        revenue = packs * price
        scenarios[name] = {
            "access_rate": round(access, 4),
            "share": round(share, 4),
            "price_per_pack_rub": round(price, 2),
            "patients_treated": round(treated),
            "packs": round(packs),
            "revenue_rub": round(revenue),
            "revenue_mln_rub": round(revenue / 1_000_000, 1),
        }

    base = scenarios.get("base", {})
    step = cohort * float(assumptions["access_rate"]) * 0.01
    packs_per_share_point = step * float(assumptions["months"]) * float(assumptions["packs_per_month"])
    revenue_per_share_point = packs_per_share_point * float(assumptions["price_per_pack_rub"])

    return {
        "ok": True,
        "formula": FORMULA,
        "cohort_patients": round(cohort),
        "assumptions": {k: assumptions.get(k) for k in REQUIRED + ["launch_year"]},
        "scenarios": scenarios,
        "sensitivity": {
            "revenue_per_1pp_share_rub": round(revenue_per_share_point),
            "packs_per_1pp_share": round(packs_per_share_point),
        },
        "notes": [
            "Значения по умолчанию — демонстрационные допущения, их нужно заменить выгрузкой.",
            "Модель не учитывает скидки, госзакупки и график выхода на рынок по месяцам.",
            "Выручка считается как «достижимая» при указанной цене и доле назначений.",
        ],
    }


FORMULA = (
    "patients = population × eligible_fraction; "
    "treated = patients × access_rate × share; "
    "packs = treated × months × packs_per_month; "
    "revenue = packs × price_per_pack"
)
