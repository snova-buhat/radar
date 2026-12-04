"""Когорта РПЖ: прозрачная воронка от новых случаев до пациентов на терапии.

Модель стартует из годового потока новых случаев, а не из контингента на учёте:
контингент 343 636 включает радикально пролеченных и не равен числу пациентов
с mCRPC. Каждый шаг воронки показывает тип входа: данные или допущение.
"""

from __future__ import annotations

from typing import Any

from .assumptions import ASSUMPTIONS, KAPRIN, KAPRIN_URL, defaults

STEP_ORDER = [
    "incidence_2024",
    "share_stage_iv",
    "m1_share_of_iv",
    "mcrpc_share_of_m1",
    "post_arpi_share",
    "hrr_tested_share",
    "brca_share",
    "eligible_share",
    "access_share",
]

SCENARIOS = {
    "monotherapy_hrr": {
        "label": "Монотерапия: BRCA/HRR после ARPI",
        "steps": STEP_ORDER,
        "trial": "KI-16",
        "note": "PROfound cohort A: BRCA1/2 или ATM, прогрессия на абиратероне/энзалутамиде.",
    },
    "combination_1l": {
        "label": "Комбинация: 1-я линия mCRPC без отбора",
        "steps": [
            "incidence_2024",
            "share_stage_iv",
            "m1_share_of_iv",
            "mcrpc_share_of_m1",
            "eligible_share",
            "access_share",
        ],
        "trial": "KI-17",
        "note": "PROpel: олапариб + абиратерон + преднизон в 1-й линии mCRPC, без отбора по HRR.",
    },
}


def _value(params: dict[str, Any], key: str, level: str) -> float:
    item = params.get(key) or ASSUMPTIONS[key]
    if level == "low":
        return float(item.get("low", item["value"]))
    if level == "high":
        return float(item.get("high", item["value"]))
    return float(item.get("value", item["value"]))


def compute(params: dict[str, Any] | None = None) -> dict[str, Any]:
    params = params or defaults()
    scenarios: dict[str, Any] = {}

    for name, cfg in SCENARIOS.items():
        scenarios[name] = _run_funnel(params, cfg["steps"], cfg["label"], cfg["trial"], cfg["note"])

    return {
        "ok": True,
        "method": "Годовой поток: новые случаи × доли отбора. Контингент на учёте не используется.",
        "scenarios": scenarios,
        "warnings": [
            "IV стадия не равна M1: раздельного учёта IVA/IVB в источнике нет.",
            "Пациенты без результата HRR-теста не равны пациентам без мутации.",
            "Численность mCRPC в РФ в публичной статистике отсутствует — это модельная оценка.",
            "Для бюджета нужен региональный разрез и календарный профиль старта.",
        ],
        "sources": [{"label": KAPRIN, "url": KAPRIN_URL, "page": "142, 144"}],
    }


def _run_funnel(
    params: dict[str, Any], steps: list[str], label: str, trial: str, note: str
) -> dict[str, Any]:
    funnel: dict[str, Any] = {}
    totals: dict[str, float] = {}

    for level in ("base", "low", "high"):
        count = 1.0
        rows = []
        for key in steps:
            factor = _value(params, key, level)
            count *= factor
            rows.append(
                {
                    "key": key,
                    "label": (params.get(key) or ASSUMPTIONS[key]).get("label", key),
                    "factor": round(factor, 4),
                    "patients": round(count, 1),
                    "kind": (params.get(key) or ASSUMPTIONS[key]).get("kind", "assumption"),
                }
            )
        totals[level] = count
        if level == "base":
            funnel = {"steps": rows}

    base = totals["base"]
    return {
        "label": label,
        "trial": trial,
        "note": note,
        "funnel": funnel["steps"],
        "patients_per_year": {
            "base": round(base, 1),
            "low": round(totals["low"], 1),
            "high": round(totals["high"], 1),
        },
        "band": round(totals["high"] - totals["low"], 1),
    }
