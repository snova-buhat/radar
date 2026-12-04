"""Допущения когорты РПЖ: что взято из данных, а что является оценкой.

Каждый вход помечен kind:
- data       — число из источника (Каприн и соавт., 2024);
- assumption — расчётная оценка, которую можно и нужно менять.
"""

from __future__ import annotations

from typing import Any

KAPRIN_URL = "https://glavonco.ru/upload/onco2024.pdf"
KAPRIN = "Каприн А.Д. и соавт. Онкопомощь в России за 2024 год"

# Базовые допущения. Границы low/high заданы там, где оценка действительно неопределённа.
ASSUMPTIONS: dict[str, dict[str, Any]] = {
    "incidence_2024": {
        "label": "Новые случаи РПЖ за 2024 год",
        "value": 59405,
        "low": 59405,
        "high": 59405,
        "kind": "data",
        "unit": "пациенты/год",
        "source": f"{KAPRIN}, с. 142",
        "url": KAPRIN_URL,
        "note": "Впервые взяты на учёт. Это поток за год, а не контингент.",
    },
    "share_stage_iv": {
        "label": "Доля IV стадии при диагностике",
        "value": 0.181,
        "low": 0.181,
        "high": 0.181,
        "kind": "data",
        "unit": "доля",
        "source": f"{KAPRIN}, с. 144",
        "url": KAPRIN_URL,
        "note": "IV стадия не тождественна M1: IVA включает N1M0, IVB — M1.",
    },
    "m1_share_of_iv": {
        "label": "Доля M1 внутри IV стадии",
        "value": 0.60,
        "low": 0.45,
        "high": 0.75,
        "kind": "assumption",
        "unit": "доля",
        "source": "Оценка: раздельного учёта IVA/IVB в публикации нет",
        "note": "Требует проверки по региональным регистрам или первичным документам.",
    },
    "mcrpc_share_of_m1": {
        "label": "Доля M1, доходящих до mCRPC за горизонт",
        "value": 0.50,
        "low": 0.35,
        "high": 0.65,
        "kind": "assumption",
        "unit": "доля",
        "source": "Оценка на горизонте 2–3 лет",
        "note": "Зависит от линии АДТ/ARPI и интенсивности наблюдения.",
    },
    "post_arpi_share": {
        "label": "Доля mCRPC после нового гормонального препарата",
        "value": 0.60,
        "low": 0.45,
        "high": 0.75,
        "kind": "assumption",
        "unit": "доля",
        "source": "Оценка практики назначения ARPI в РФ",
        "note": "Для монотерапии олапарибом показание требует предшествующего ARPI.",
    },
    "hrr_tested_share": {
        "label": "Доля прошедших тестирование HRR/BRCA",
        "value": 0.30,
        "low": 0.15,
        "high": 0.50,
        "kind": "assumption",
        "unit": "доля",
        "source": "Оценка доступности молекулярного тестирования",
        "note": "Пациенты без результата теста — отдельная неопределённость, а не «нет мутации».",
    },
    "brca_share": {
        "label": "Доля BRCA1/2 среди протестированных",
        "value": 0.12,
        "low": 0.08,
        "high": 0.16,
        "kind": "assumption",
        "unit": "доля",
        "source": "Ориентир по литературе для mCRPC; требует локальной валидации",
        "note": "BRCA2 и ATM дают разную величину эффекта — не усреднять вслепую.",
    },
    "eligible_share": {
        "label": "Доля соответствующих критериям и инструкции",
        "value": 0.70,
        "low": 0.55,
        "high": 0.85,
        "kind": "assumption",
        "unit": "доля",
        "source": "Оценка по критериям включения и функциональному статусу",
        "note": "Проверять по актуальной инструкции и критериям КИ.",
    },
    "access_share": {
        "label": "Доля с реальным доступом к терапии",
        "value": 0.60,
        "low": 0.35,
        "high": 0.80,
        "kind": "assumption",
        "unit": "доля",
        "source": "Оценка финансирования и логистики",
        "note": "Отличается по регионам; для бюджета нужен региональный разрез.",
    },
}


def defaults() -> dict[str, dict[str, Any]]:
    return {k: dict(v) for k, v in ASSUMPTIONS.items()}


def overview() -> list[dict[str, Any]]:
    return [
        {
            "key": k,
            "label": v["label"],
            "value": v["value"],
            "low": v["low"],
            "high": v["high"],
            "kind": v["kind"],
            "unit": v["unit"],
            "source": v["source"],
            "note": v["note"],
        }
        for k, v in ASSUMPTIONS.items()
    ]
