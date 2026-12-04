"""Два позиционирования олапариба: монотерапия HRR и комбинация 1-й линии.

Числа эффекта берутся из справочника (KI-16 PROfound cohort A, KI-17 PROpel)
и проверяются регулярным выражением по тексту. Если текст изменится, сценарий
помечается как «требует проверки», а не молча подставляет старое число.
"""

from __future__ import annotations

import re
from typing import Any

PAIR_RE = re.compile(r"(\d+[.,]\d+)\s*против\s*(\d+[.,]\d+)\s*мес", re.I)
HR_RE = re.compile(r"HR\s*([\d.,]+)", re.I)


def _num(value: str) -> float:
    return float(value.replace(",", "."))


def parse_pair(text: str | None) -> tuple[float, float] | None:
    if not text:
        return None
    m = PAIR_RE.search(text)
    if not m:
        return None
    return _num(m.group(1)), _num(m.group(2))


def parse_hr(text: str | None) -> float | None:
    if not text:
        return None
    m = HR_RE.search(text)
    return _num(m.group(1)) if m else None


def _trial(registry: dict[str, Any], trial_id: str) -> dict[str, Any]:
    for t in registry.get("trials", []):
        if t.get("id") == trial_id:
            return t
    raise KeyError(f"В справочнике нет {trial_id}")


def _registration(registry: dict[str, Any]) -> dict[str, Any] | None:
    for row in registry.get("registration", []):
        if "олапариб" in (row.get("regimen") or "").lower():
            return row
    return None


def _scenario(
    registry: dict[str, Any],
    *,
    key: str,
    label: str,
    trial_id: str,
    with_partner: bool,
    positioning: str,
    cohort_key: str,
    decision: dict[str, Any],
) -> dict[str, Any]:
    t = _trial(registry, trial_id)
    pair = parse_pair(t.get("endpoint_result"))
    warning = None
    if not pair:
        pair = (0.0, 0.0)
        warning = "Не удалось разобрать медианы rPFS из текста — проверьте запись вручную."

    return {
        "key": key,
        "label": label,
        "trial_id": trial_id,
        "trial_name": t.get("name"),
        "phase": t.get("phase"),
        "population": t.get("population"),
        "n": t.get("n"),
        "regimen": t.get("experimental"),
        "comparator": t.get("control"),
        "with_partner": with_partner,
        "pfs_months": {"new": pair[0], "comparator": pair[1]},
        "hr": parse_hr(t.get("endpoint_result")),
        "os_text": t.get("os"),
        "orr_text": t.get("orr"),
        "safety_text": t.get("safety"),
        "context": t.get("context"),
        "sources": t.get("sources", []),
        "cohort_scenario": cohort_key,
        "positioning": positioning,
        "decision": decision,
        "warning": warning,
    }


def build_scenarios(registry: dict[str, Any]) -> dict[str, Any]:
    registration = _registration(registry) or {}

    mono = _scenario(
        registry,
        key="monotherapy_hrr",
        label="Монотерапия: BRCA/HRR после ARPI",
        trial_id="KI-16",
        with_partner=False,
        positioning=(
            "Узкая биомаркерная ниша: BRCA1/2 или ATM, прогрессия на абиратероне/энзалутамиде. "
            "Высокая неудовлетворённая потребность, но малый годовой поток пациентов."
        ),
        cohort_key="monotherapy_hrr",
        decision={
            "action": "наблюдать",
            "rationale": "Ниша мала по объёму, но служит якорем доказательств для HRR-направления.",
            "alternative": "лицензирование при подтверждении прав и расширении показания",
            "main_risk": "Когорта в РФ — десятки пациентов в год; эффект различается для BRCA2 и ATM.",
            "triggers": [
                "расширение показания за пределы BRCA/HRR",
                "подтверждение патентного статуса и территории",
                "появление данных по комбинациям у конкурентов",
            ],
        },
    )

    combo = _scenario(
        registry,
        key="combination_1l",
        label="Комбинация: 1-я линия mCRPC",
        trial_id="KI-17",
        with_partner=True,
        positioning=(
            "Широкая когорта 1-й линии mCRPC без отбора по HRR. Коммерчески значимый объём, "
            "но конкуренция с комбинациями нирапариба и талазопариба и незначимый OS в ITT."
        ),
        cohort_key="combination_1l",
        decision={
            "action": "лицензирование",
            "rationale": "Широкая когорта и положительный rPFS; вход возможен через сделку.",
            "alternative": "производство после подтверждения патентного статуса и истечения прав",
            "main_risk": "OS в ITT статистически не значим; конкуренты уже имеют комбинации с ARPI.",
            "triggers": [
                "подтверждение или опровержение влияния на OS",
                "изменение регуляторного показания в РФ",
                "истечение патентной защиты и появление дженериков",
                "цена и доля замещения в бюджете",
            ],
        },
    )

    return {
        "candidate": {
            "inn": "олапариб",
            "brand_ru": "Линпарза",
            "mechanism": "ингибитор PARP",
            "registration": registration,
        },
        "scenarios": [mono, combo],
        "registration": registration,
        "note": (
            "Оба сценария используют один препарат, но разные популяции и схемы. "
            "Нельзя переносить rPFS из одного сценария в другой."
        ),
    }
