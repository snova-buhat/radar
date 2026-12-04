"""Фармакоэкономика: стоимость цикла, CER/ICER, бюджет и LTV.

Расчёт учебный: цены и часть допущений демонстрационные, помечены kind.
Единица эффекта — год rPFS; блок QALY считается отдельно и не смешивается с CER.
"""

from __future__ import annotations

import math
from typing import Any

DEFAULTS: dict[str, dict[str, Any]] = {
    "dose_mg_per_day": {
        "label": "Суточная доза олапариба, мг",
        "value": 600,
        "kind": "data",
        "source": "300 мг два раза в сутки (инструкция Линпарза)",
    },
    "tablet_mg": {
        "label": "Дозировка таблетки, мг",
        "value": 150,
        "kind": "data",
        "source": "таблетки 100/150 мг; расчёт для 150 мг",
    },
    "tablets_per_pack": {
        "label": "Таблеток в упаковке",
        "value": 56,
        "kind": "assumption",
        "source": "демонстрационная фасовка; проверить по ГРЛС/ЕИС",
    },
    "price_per_pack_rub": {
        "label": "Цена упаковки, ₽",
        "value": 250000,
        "kind": "assumption",
        "source": "демонстрационная цена; заменить ценой ЕИС/ЖНВЛП",
    },
    "days_per_month": {"label": "Дней в месяце", "value": 30, "kind": "assumption", "source": "условно"},
    "comparator_monthly_rub": {
        "label": "Стоимость сравнения в месяц, ₽",
        "value": 150000,
        "kind": "assumption",
        "source": "смена ARPI; демонстрационная цена",
    },
    "partner_monthly_rub": {
        "label": "Партнёр схемы (абиратерон+преднизон), ₽/мес",
        "value": 30000,
        "kind": "assumption",
        "source": "демонстрационная цена",
    },
    "monitoring_monthly_rub": {
        "label": "Введение и мониторинг, ₽/мес",
        "value": 15000,
        "kind": "assumption",
        "source": "оценка; заменить тарифами ОМС/ВМП",
    },
    "horizon_months": {
        "label": "Общий горизонт модели, мес",
        "value": 24,
        "kind": "assumption",
        "source": "учебный горизонт; для решения нужен клинический обоснованный",
    },
    "substitution_share": {
        "label": "Доля замещения сравнения кандидатом",
        "value": 0.20,
        "kind": "assumption",
        "source": "сценарий внедрения",
    },
    "util_pfs": {"label": "Utility без прогрессирования", "value": 0.80, "kind": "assumption", "source": "учебное значение"},
    "util_post": {"label": "Utility после прогрессирования", "value": 0.60, "kind": "assumption", "source": "учебное значение"},
    "ae_disutility": {"label": "Потери QALY из-за НЯ", "value": 0.00, "kind": "assumption", "source": "не оценено"},
}


def defaults() -> dict[str, dict[str, Any]]:
    return {k: dict(v) for k, v in DEFAULTS.items()}


def overview() -> list[dict[str, Any]]:
    return [
        {
            "key": k,
            "label": v["label"],
            "value": v["value"],
            "kind": v["kind"],
            "source": v["source"],
            "unit": "₽/мес" if k.endswith("_monthly_rub") else ("₽" if k.endswith("_rub") else ""),
        }
        for k, v in DEFAULTS.items()
    ]


def _val(params: dict[str, Any], key: str, default_key: str | None = None) -> float:
    item = params.get(key) or DEFAULTS[key]
    return float(item.get("value", item) if isinstance(item, dict) else item)


def regimen_monthly(params: dict[str, Any], with_partner: bool) -> dict[str, Any]:
    dose = _val(params, "dose_mg_per_day")
    tablet = _val(params, "tablet_mg")
    per_pack = _val(params, "tablets_per_pack")
    days = _val(params, "days_per_month")
    price = _val(params, "price_per_pack_rub")

    tablets_month = math.ceil(dose / tablet * days)
    packs_month = tablets_month / per_pack
    drug = packs_month * price
    partner = _val(params, "partner_monthly_rub") if with_partner else 0.0
    monitoring = _val(params, "monitoring_monthly_rub")
    total = drug + partner + monitoring

    return {
        "tablets_per_month": tablets_month,
        "packs_per_month": round(packs_month, 3),
        "drug_monthly_rub": round(drug),
        "partner_monthly_rub": round(partner),
        "monitoring_monthly_rub": round(monitoring),
        "total_monthly_rub": round(total),
        "total_annual_rub": round(total * 12),
    }


def _qaly(pfs_months: float, horizon_months: float, params: dict[str, Any]) -> float:
    pfs_years = min(pfs_months, horizon_months) / 12
    post_years = max(0.0, horizon_months / 12 - pfs_years)
    q = pfs_years * _val(params, "util_pfs") + post_years * _val(params, "util_post")
    return round(max(0.0, q - _val(params, "ae_disutility")), 4)


def analyze(
    params: dict[str, Any],
    *,
    new_pfs_months: float,
    comparator_pfs_months: float,
    cohort_patients: float,
    with_partner: bool,
    comparator_monthly_rub: float | None = None,
) -> dict[str, Any]:
    """Сравнение схемы с компаратором на общем горизонте."""
    horizon = _val(params, "horizon_months")
    new = regimen_monthly(params, with_partner)
    comp_total = comparator_monthly_rub if comparator_monthly_rub is not None else _val(params, "comparator_monthly_rub")
    comp_monthly = comp_total + _val(params, "monitoring_monthly_rub")

    new_duration = min(new_pfs_months, horizon)
    comp_duration = min(comparator_pfs_months, horizon)

    new_cost = new["total_monthly_rub"] * new_duration
    comp_cost = comp_monthly * comp_duration
    new_effect = new_duration / 12
    comp_effect = comp_duration / 12

    delta_cost = new_cost - comp_cost
    delta_effect = new_effect - comp_effect
    icer = delta_cost / delta_effect if delta_effect > 0 else None

    qaly_new = _qaly(new_pfs_months, horizon, params)
    qaly_comp = _qaly(comparator_pfs_months, horizon, params)
    delta_qaly = qaly_new - qaly_comp
    icur = delta_cost / delta_qaly if delta_qaly > 0 else None

    substitution = _val(params, "substitution_share")
    patients_on_new = cohort_patients * substitution
    budget_impact = patients_on_new * delta_cost

    return {
        "ok": True,
        "regimen": new,
        "comparator_monthly_rub": round(comp_monthly),
        "horizon_months": horizon,
        "pfs_months": {"new": new_pfs_months, "comparator": comparator_pfs_months},
        "same_horizon": {
            "treatment_months": {"new": new_duration, "comparator": comp_duration},
            "cost_rub": {"new": round(new_cost), "comparator": round(comp_cost)},
            "effect_years": {"new": round(new_effect, 3), "comparator": round(comp_effect, 3)},
        },
        "cer_rub_per_pfs_year": {
            "new": round(new_cost / new_effect) if new_effect else None,
            "comparator": round(comp_cost / comp_effect) if comp_effect else None,
        },
        "incremental": {
            "cost_rub": round(delta_cost),
            "effect_years": round(delta_effect, 3),
            "icer_rub_per_pfs_year": round(icer) if icer else None,
        },
        "qaly": {
            "new": qaly_new,
            "comparator": qaly_comp,
            "delta": round(delta_qaly, 3),
            "icur_rub_per_qaly": round(icur) if icur else None,
        },
        "budget": {
            "cohort_patients": round(cohort_patients),
            "substitution_share": substitution,
            "patients_on_new": round(patients_on_new),
            "impact_rub": round(budget_impact),
        },
        "ltv_rub_per_patient": round(new_cost),
        "formula": (
            "regimen = packs/мес × цена + партнёр + мониторинг; "
            "CER = затраты / годы rPFS; ICER = Δзатраты / Δэффект; "
            "budget = пациенты × доля замещения × Δзатраты"
        ),
        "caveats": [
            "Медиана rPFS не равна ожидаемым годам жизни; для QALY нужна модель состояний.",
            "CER/ICER выражены в ₽ за год rPFS, а не за QALY.",
            "Цены и часть допущений демонстрационные — заменить выгрузкой ЕИС/ЖНВЛП.",
            "Горизонт 24 месяца учебный; при другом горизонте вывод ICER может измениться.",
        ],
    }
