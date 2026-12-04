"""Коннекторы японского (jRCT) и китайского (CDE/ChiCTR) реестров.

Оба реестра не отдают машиночитаемых данных без обхода защиты:
- jRCT: публичного API нет, результаты поиска рендерятся JS, форма защищена CSRF;
- CDE/ChiCTR: антибот-защита, ответ 202/JS-челлендж.

Коннектор не имитирует данные: он фиксирует статус источника и принимает
ручной экспорт по документированной схеме. Это соответствует требованию кейса
показывать, когда данных нет и когда источник недоступен.
"""

from __future__ import annotations

import csv
import re
from datetime import date
from pathlib import Path
from typing import Any

import requests

from ..config import MANUAL
from ..models import utc_now
from .base import SourceResult

MANUAL_SCHEMA = [
    "registry_id", "title", "molecule_name", "other_names", "phase", "status",
    "sponsor", "conditions", "countries", "start_date", "event_date", "url",
]

OPTIONAL_SCHEMA = ["posted_date", "country_site", "source_downloaded_at", "molecule_aliases_confirmed", "sponsor_country", "export_country"]
REGISTRY_PATTERNS = {"jrct": re.compile(r"^jRCT[0-9A-Za-z]+$"), "cde_chictr": re.compile(r"^(CTR|ChiCTR|CDE)[0-9A-Za-z-]+$", re.I)}


def _valid_date(value: str, field: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field}: ожидается дата ISO YYYY-MM-DD, получено {value!r}") from exc
    return value


def _read_manual(filename: str, source: str, geography: str) -> SourceResult:
    path = MANUAL / filename
    if not path.exists():
        return SourceResult(
            source=source,
            geography=geography,
            status="unavailable",
            records=[],
            note=(
                f"Ручной экспорт не найден: ожидается {path.relative_to(MANUAL.parent.parent)} "
                f"со столбцами {', '.join(MANUAL_SCHEMA)}"
            ),
        )
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    seen: set[str] = set()
    with path.open(encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fields = set(reader.fieldnames or [])
        missing = [name for name in MANUAL_SCHEMA if name not in fields]
        if missing:
            return SourceResult(source, geography, "invalid", note=f"Отсутствуют обязательные колонки: {', '.join(missing)}",
                                url=str(path), rejected_records=1, errors=[f"header: missing columns {missing}"], fetched_at=utc_now())
        for line, row in enumerate(reader, 2):
            try:
                registry_id = (row.get("registry_id") or "").strip()
                if not registry_id or not REGISTRY_PATTERNS[source].fullmatch(registry_id):
                    raise ValueError(f"registry_id недопустим для {source}: {registry_id!r}")
                if registry_id in seen:
                    raise ValueError(f"повторный registry_id {registry_id}")
                required_values = ("title", "molecule_name", "phase", "status", "sponsor", "conditions", "event_date", "url")
                for field in required_values:
                    if not (row.get(field) or "").strip():
                        raise ValueError(f"пустое обязательное поле {field}")
                phase = (row.get("phase") or "").strip()
                if phase not in {"1", "2", "3", "4", "1/2", "2/3", "N/A", "NA"}:
                    raise ValueError(f"недопустимая phase: {phase!r}")
                url = (row.get("url") or "").strip()
                from urllib.parse import urlparse
                parsed = urlparse(url)
                if parsed.scheme != "https" or not parsed.netloc or registry_id.lower() not in url.lower():
                    raise ValueError("url должен быть HTTPS-ссылкой на запись и содержать registry_id")
                start_date = _valid_date(row.get("start_date", ""), "start_date")
                event_date = _valid_date(row.get("event_date", ""), "event_date")
                posted_date = _valid_date(row.get("posted_date", ""), "posted_date")
                seen.add(registry_id)
            except ValueError as exc:
                errors.append(f"строка {line}: {exc}")
                continue
            rows.append(
                {
                    "registry_id": registry_id,
                    "title": row["title"].strip(),
                    "intervention_title": row["molecule_name"].strip(),
                    "interventions": [
                        {
                            "name": row["molecule_name"].strip(),
                            "type": "DRUG",
                            "other_names": [
                                x.strip()
                                for x in (row.get("other_names") or "").split(";")
                                if x.strip()
                            ],
                        }
                    ],
                    "phases": [phase],
                    "status": row.get("status", "").strip(),
                    "sponsor": row.get("sponsor", "").strip(),
                    "conditions": [
                        x.strip() for x in (row.get("conditions") or "").split(";") if x.strip()
                    ],
                    "countries": [
                        x.strip() for x in (row.get("countries") or "").split(";") if x.strip()
                    ],
                    "start_date": start_date,
                    "event_date": event_date,
                    "posted_date": posted_date,
                    "source_url": url,
                    "source_downloaded_at": (row.get("source_downloaded_at") or "").strip() or utc_now(),
                    "raw_ref": f"{source}:{registry_id}",
                    "summary": "",
                    "eligibility": "",
                    "primary_outcome": "",
                    "design": {},
                    "enrollment": None,
                    "study_type": "INTERVENTIONAL",
                    "sponsor_class": "",
                    "sponsor_country": (row.get('sponsor_country') or '').strip() or None,
                    "export_country": (row.get('export_country') or '').strip() or None,
                }
            )
    return SourceResult(
        source=source,
        geography=geography,
        status="invalid" if errors else ("loaded" if rows else "empty"),
        records=rows,
        note=(f"Импортировано: {len(rows)}; отклонено: {len(errors)}" +
              (f". {errors[0]}" if errors else "") +
              (". Шаблон пуст: страна не покрыта ручными данными." if not rows and not errors else "")),
        url=str(path),
        fetched_at=utc_now(),
        rejected_records=len(errors), errors=errors,
        coverage_type="national_registry_manual_export",
    )


def probe_jrct() -> SourceResult:
    """Проверяет доступность jRCT и возвращает честный статус."""
    url = "https://jrct.mhlw.go.jp/search"
    try:
        resp = requests.get(
            url,
            timeout=15,
            headers={"User-Agent": "IzvarinoRadar/0.1 (research prototype)"},
        )
        has_form = 'name="reg_plobrem_1"' in resp.text
        note = (
            "Автоматический импорт не используется. Официальный интерактивный экспорт "
            "доступен в портале при соблюдении условий использования; подготовьте CSV вручную."
            if has_form
            else "Ответ не содержит ожидаемой формы поиска."
        )
        return SourceResult(
            source="jrct",
            geography="JP",
            status="unavailable",
            records=[],
            note=note,
            url=url,
            fetched_at=utc_now(),
        )
    except Exception as exc:  # noqa: BLE001
        return SourceResult(
            source="jrct",
            geography="JP",
            status="unavailable",
            records=[],
            note=f"Источник недоступен: {type(exc).__name__}",
            url=url,
            fetched_at=utc_now(),
        )


def load_jp(probe: bool = False) -> SourceResult:
    manual = _read_manual("jp_export.csv", "jrct", "JP")
    if manual.records or manual.status == "invalid":
        return manual
    if probe:
        return probe_jrct()
    return manual


def load_cn() -> SourceResult:
    manual = _read_manual("cn_export.csv", "cde_chictr", "CN")
    if manual.records or manual.status in {"invalid", "empty"}:
        return manual
    return SourceResult(
        source="cde_chictr",
        geography="CN",
        status="unavailable",
        records=[],
        note=(
            "CDE и ChiCTR закрыты антибот-защитой (HTTP 202 / JS-челлендж). "
            "Ожидается ручной экспорт data/manual/cn_export.csv."
        ),
        url="https://www.chinadrugtrials.org.cn",
        fetched_at=utc_now(),
    )
