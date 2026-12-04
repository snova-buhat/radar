"""Импорт справочника по РПЖ (XLSX) в нормализованный JSON.

Источник — «Prostate_Cancer_Trial_Registry.xlsx» (версия 21.11.2026).
Модуль не переписывает смысл ячеек: текстовые статусы (НП, NR, NOT_EXTRACTED)
сохраняются как есть, чтобы «нет данных» не превращалось в ноль.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import openpyxl

ROOT = Path(__file__).resolve().parent.parent.parent
SOURCE = ROOT / "data" / "prostate" / "source" / "Prostate_Cancer_Trial_Registry.xlsx"
OUT = ROOT / "data" / "prostate" / "registry.json"

TRIAL_HEADERS = {
    "ID": "id",
    "Исследование": "name",
    "Публикации": "publications",
    "Фаза": "phase",
    "Состояние болезни": "disease_state",
    "Популяция": "population",
    "N включённых": "n",
    "Экспериментальная схема": "experimental",
    "Контроль": "control",
    "Тип точки прогрессирования": "endpoint_type",
    "Результат этой точки": "endpoint_result",
    "OS": "os",
    "ORR": "orr",
    "PR rate": "pr",
    "Безопасность": "safety",
    "Контекст и ограничения": "context",
    "Первичные источники": "sources",
    "Дата проверки": "check_date",
    "Статус PFS": "status_pfs",
    "Статус OS": "status_os",
    "Статус ORR": "status_orr",
    "Статус PR": "status_pr",
    "Статус безопасности": "status_safety",
}


def _text(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    if s in {"", "None", "nan"}:
        return None
    return s


def _num(value: Any) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else value
    s = str(value).replace(",", ".").replace(" ", "")
    try:
        f = float(s)
        return int(f) if f.is_integer() else f
    except ValueError:
        return None


def _sources(value: Any) -> list[str]:
    s = _text(value)
    if not s:
        return []
    parts = [p.strip() for p in re.split(r"[\n;]+", s)]
    return [p for p in parts if p and p.lower() != "none"]


def _header_index(ws, key: str = "ID") -> int:
    for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
        if row and _text(row[0]) == key:
            return i
    raise ValueError(f"Не найдена строка заголовка «{key}» в листе {ws.title}")


def _rows(ws, header_row: int) -> list[dict[str, Any]]:
    headers = [ _text(c) or f"col{i}" for i, c in enumerate(next(ws.iter_rows(min_row=header_row, max_row=header_row, values_only=True))) ]
    out = []
    for row in ws.iter_rows(min_row=header_row + 1, values_only=True):
        if not any(_text(v) for v in row):
            continue
        out.append({headers[i]: row[i] if i < len(row) else None for i in range(len(headers))})
    return out


def _sheet_trials(wb) -> list[dict[str, Any]]:
    ws = wb["Исследования"]
    header_row = _header_index(ws, "ID")
    trials = []
    for raw in _rows(ws, header_row):
        item = {}
        for ru, key in TRIAL_HEADERS.items():
            value = raw.get(ru)
            if key == "n":
                item[key] = _num(value)
            elif key == "sources":
                item[key] = _sources(value)
            else:
                item[key] = _text(value)
        if item.get("id"):
            trials.append(item)
    return trials


def _sheet_drugs(wb) -> list[dict[str, Any]]:
    ws = wb["Препараты"]
    header_row = _header_index(ws, "МНН")
    out = []
    for raw in _rows(ws, header_row):
        if not _text(raw.get("МНН")):
            continue
        out.append(
            {
                "inn": _text(raw.get("МНН")),
                "trials": _text(raw.get("Исследования")),
                "trial_ids": [x.strip() for x in (_text(raw.get("ID исследований")) or "").split(";") if x.strip()],
                "role": _text(raw.get("Роль в данных")),
                "registration_context": _text(raw.get("Регистрационный контекст")),
            }
        )
    return out


def _sheet_registration(wb) -> list[dict[str, Any]]:
    ws = wb["Регистрация РФ"]
    header_row = _header_index(ws, "МНН или режим")
    out = []
    for raw in _rows(ws, header_row):
        if not _text(raw.get("МНН или режим")):
            continue
        out.append(
            {
                "regimen": _text(raw.get("МНН или режим")),
                "product": _text(raw.get("Препарат и реквизиты")),
                "indication": _text(raw.get("Показание в найденном источнике")),
                "verification_level": _text(raw.get("Уровень проверки")),
                "grls_status": _text(raw.get("Статус ГРЛС")),
                "sources": _sources(raw.get("Первичные источники")),
                "check_date": _text(raw.get("Дата проверки")),
            }
        )
    return out


def _sheet_criteria(wb) -> list[dict[str, Any]]:
    ws = wb["Критерии"]
    header_row = _header_index(ws, "Код")
    out = []
    for raw in _rows(ws, header_row):
        if not _text(raw.get("Код")):
            continue
        out.append(
            {
                "code": _text(raw.get("Код")),
                "name": _text(raw.get("Название или профиль")),
                "definition": _text(raw.get("Определение")),
                "context": _text(raw.get("Обязательный контекст")),
                "source": _text(raw.get("Источник")),
            }
        )
    return out


def _sheet_rf(wb) -> tuple[list[dict[str, Any]], list[str]]:
    ws = wb["РФ 2024"]
    header_row = _header_index(ws, "Показатель")
    stats, notes = [], []
    for raw in _rows(ws, header_row):
        label = _text(raw.get("Показатель"))
        if not label:
            continue
        value = _num(raw.get("Значение"))
        if value is None:
            notes.append(" ".join(x for x in [label, _text(raw.get("Значение")), _text(raw.get("Единица"))] if x))
            continue
        stats.append(
            {
                "indicator": label,
                "value": value,
                "unit": _text(raw.get("Единица")),
                "page": _text(raw.get("Печатная страница")),
                "source": _text(raw.get("Источник")),
            }
        )
    return stats, notes


def _sheet_fe(wb) -> dict[str, Any]:
    ws = wb["Пример ФЭ"]
    values: dict[str, Any] = {}
    for row in ws.iter_rows(values_only=True):
        label = _text(row[0]) if row else None
        if not label:
            continue
        if len(row) > 1 and _num(row[1]) is not None and label not in values:
            values[label] = _num(row[1])
        if len(row) > 2 and _num(row[2]) is not None:
            values.setdefault(label + " (B)", _num(row[2]))
    return {
        "inputs": values,
        "note": "Учебные формулы без реальных цен; для решения нужны текущие затраты, цены и исходы.",
        "source": {
            "CER/ICER": "Ягудина и Скулкова, 2011",
            "QALY": "GOV.UK, 2020",
            "budget impact": "ISPOR, 2014",
        },
    }


def _sheet_rules(wb) -> list[dict[str, str]]:
    ws = wb["Как использовать"]
    header_row = _header_index(ws, "Тема")
    out = []
    for raw in _rows(ws, header_row):
        if not _text(raw.get("Тема")):
            continue
        out.append(
            {
                "topic": _text(raw.get("Тема")) or "",
                "rule": _text(raw.get("Правило")) or "",
                "consequence": _text(raw.get("Практическое следствие")) or "",
            }
        )
    return out


def load_registry(path: Path | None = None) -> dict[str, Any]:
    path = path or SOURCE
    if not path.exists():
        raise FileNotFoundError(f"Нет справочника: {path}")
    wb = openpyxl.load_workbook(path, data_only=True)
    trials = _sheet_trials(wb)
    rf_stats, rf_notes = _sheet_rf(wb)

    warnings: list[str] = []
    if not trials:
        warnings.append("Лист «Исследования» пуст")
    if not any(t["id"] in {"KI-16", "KI-17"} for t in trials):
        warnings.append("Не найдены KI-16/KI-17 (олапариб)")

    sha = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    return {
        "meta": {
            "source_file": path.name,
            "sha256": sha,
            "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "version": "21.11.2026",
            "counts": {
                "trials": len(trials),
                "drugs": len(_sheet_drugs(wb)),
                "registration": len(_sheet_registration(wb)),
                "criteria": len(_sheet_criteria(wb)),
                "rf_stats": len(rf_stats),
            },
            "warnings": warnings,
        },
        "trials": trials,
        "drugs": _sheet_drugs(wb),
        "registration": _sheet_registration(wb),
        "criteria": _sheet_criteria(wb),
        "rf_stats": rf_stats,
        "rf_notes": rf_notes,
        "fe_example": _sheet_fe(wb),
        "usage_rules": _sheet_rules(wb),
    }


def save_registry(data: dict[str, Any], path: Path | None = None) -> Path:
    path = path or OUT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    return path


def load_saved(path: Path | None = None) -> dict[str, Any] | None:
    path = path or OUT
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
