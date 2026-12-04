"""Российские данные: только реальные выгрузки.

Принципы:
- ничего не создаётся автоматически;
- нет файла — статус `unavailable`, а не демонстрационное значение;
- каждая запись несёт источник; отсутствие цены — `null`, а не ноль;
- альтернативы фильтруются по направлению, нозологии и линии, а не отдаются все подряд.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "russian"


@dataclass
class DatasetStatus:
    name: str
    status: str  # loaded | unavailable | invalid
    records: int
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "records": self.records,
            "note": self.note,
        }


class RussianData:
    def __init__(self, base: Path | None = None):
        self.base = base or DATA
        self._status: dict[str, DatasetStatus] = {}
        self.epidemiology = self._load("epidemiology.json", "prostate")
        self.guidelines = self._load("guidelines.json", "prostate")
        self.grls = self._load_grls()

    # -- загрузка ---------------------------------------------------------
    def _read(self, name: str) -> tuple[Any | None, str, str]:
        path = self.base / name
        if not path.exists():
            return None, "unavailable", f"Нет файла {path.name}"
        try:
            return json.loads(path.read_text(encoding="utf-8")), "loaded", ""
        except (OSError, json.JSONDecodeError) as exc:
            return None, "invalid", f"{type(exc).__name__}: {exc}"

    def _load(self, name: str, unit: str) -> dict[str, Any]:
        data, status, note = self._read(name)
        count = 0
        if isinstance(data, dict):
            count = len([k for k in data if not k.startswith("_")])
        elif isinstance(data, list):
            count = len(data)
        self._status[name] = DatasetStatus(name, status, count, note)
        return data or {}

    def _load_grls(self) -> dict[str, Any]:
        data, status, note = self._read("grls.json")
        drugs = data.get("drugs", []) if isinstance(data, dict) else []
        self._status["grls.json"] = DatasetStatus("grls.json", status, len(drugs), note)
        return data or {}

    # -- статус -----------------------------------------------------------
    def status(self) -> list[dict[str, Any]]:
        return [s.to_dict() for s in self._status.values()]

    def gaps(self) -> list[str]:
        gaps = list(self.epidemiology.get("gaps", [])) + list(self.guidelines.get("gaps", []))
        for name, st in self._status.items():
            if st.status != "loaded":
                gaps.append(f"{name}: {st.status} — {st.note or 'данных нет'}")
            elif name == "grls.json" and st.records == 0:
                gaps.append("grls.json: выгрузка пуста")
        return gaps

    # -- доступ к данным --------------------------------------------------
    def epidemiology_for(self, condition: str) -> dict[str, Any] | None:
        return self.epidemiology.get(condition)

    def guidelines_for(self, condition: str) -> dict[str, Any] | None:
        return self.guidelines.get(condition)

    def grls_alternatives(
        self,
        area: str,
        condition: str | None = None,
        line: str | None = None,
    ) -> list[dict[str, Any]]:
        """Зарегистрированные альтернативы, подходящие по показанию и линии.

        Если показание не размечено, запись не подставляется «на всякий случай».
        """
        results = []
        for drug in self.grls.get("drugs", []) or []:
            if (drug.get("status") or "").lower() != "registered":
                continue
            indications = drug.get("indications") or []
            if not indications:
                continue
            matched = False
            for ind in indications:
                if ind.get("area") and ind["area"] != area:
                    continue
                if condition and ind.get("condition") not in {None, condition}:
                    continue
                if line and ind.get("line") not in {None, line}:
                    continue
                matched = True
                break
            if not matched:
                continue
            results.append(
                {
                    "inn": drug.get("inn"),
                    "trade_name": drug.get("trade_name"),
                    "reg_number": drug.get("reg_number"),
                    "price_rub": drug.get("price_rub"),
                    "oms": drug.get("oms"),
                    "source_url": drug.get("source_url"),
                }
            )
        results.sort(key=lambda x: (x["price_rub"] is None, -(x["price_rub"] or 0)))
        return results

    def registered_options(self, area: str, condition: str | None = None) -> int | None:
        """Число альтернатив или None, если выгрузки ГРЛС нет.

        None — это «нет данных», а не ноль: скоринг исключит компоненту и запишет пробел.
        """
        if self._status["grls.json"].status != "loaded":
            return None
        return len(self.grls_alternatives(area, condition))

    def ru_access_view(self, areas: Iterable[str]) -> dict[str, Any]:
        """Совместимое представление для скоринга и досье.

        Области без выгрузки не попадают в словарь: компонента останется None.
        """
        data: dict[str, Any] = {}
        for area in sorted(set(areas)):
            count = self.registered_options(area)
            if count is None:
                continue
            data[area] = {
                "registered_options": count,
                "note": "Выгрузка ГРЛС",
                "source": self.grls.get("_meta", {}).get("source", "grls.json"),
                "as_of": self.grls.get("_meta", {}).get("exported_at"),
            }
        return {
            "_meta": {
                "kind": "grls_export",
                "source": self.grls.get("_meta", {}).get("source", "нет выгрузки"),
                "as_of": self.grls.get("_meta", {}).get("exported_at"),
            },
            "areas": data,
        }
