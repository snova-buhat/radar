"""Загрузка последнего среза и сборка трёх отчётов."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

from . import audit, reports
from .config import CLEAN, OUT


def _split(value: Any) -> list[str]:
    if isinstance(value, list):
        return value
    if not isinstance(value, str) or not value.strip():
        return []
    return [x.strip() for x in value.split(";") if x.strip()]


def _json(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {}
    return {}


def _slices() -> list[dict[str, Any]]:
    path = OUT / "slices.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def load_latest(slice_id: str | None = None) -> dict[str, Any]:
    slices = _slices()
    if not slices:
        raise FileNotFoundError("Нет out/slices.json: сначала выполните radar run")
    chosen = next((s for s in slices if (s.get("slice_id") or s.get("id")) == slice_id), None)
    chosen = chosen or slices[-1]
    sid = chosen.get("slice_id") or chosen.get("id")

    events_path = CLEAN / sid / "events.csv"
    molecules_path = CLEAN / sid / "molecules.csv"
    if not events_path.exists() or not molecules_path.exists():
        raise FileNotFoundError(f"Нет очищенных данных для среза {sid}")

    events_df = pd.read_csv(events_path)
    events = []
    for row in events_df.to_dict(orient="records"):
        row["conditions"] = _split(row.get("conditions"))
        row["countries"] = _split(row.get("countries"))
        row["molecule_aliases"] = _split(row.get("molecule_aliases"))
        row["extraction"] = _json(row.get("extraction"))
        events.append(row)

    molecules = []
    for row in pd.read_csv(molecules_path).to_dict(orient="records"):
        row["conditions"] = _split(row.get("conditions"))
        row["aliases"] = _split(row.get("aliases"))
        row["events"] = _split(row.get("events"))
        row["statuses"] = _json(row.get("statuses"))
        row["delta"] = _json(row.get("delta"))
        row["score_breakdown"] = _json(row.get("score_breakdown"))
        molecules.append(row)

    run_report_path = OUT / "run_report.json"
    run_report = (
        json.loads(run_report_path.read_text(encoding="utf-8"))
        if run_report_path.exists()
        else None
    )

    by_molecule: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        by_molecule[event["molecule_id"]].append(event)

    return {
        "slice": chosen,
        "events": events,
        "molecules": molecules,
        "events_by_molecule": dict(by_molecule),
        "run_report": run_report,
    }


def run_reports(
    slice_id: str | None = None, target_cohort: dict[str, Any] | None = None
) -> dict[str, Any]:
    data = load_latest(slice_id)
    OUT.mkdir(parents=True, exist_ok=True)

    feed_path = OUT / "feed.json"
    feed_ids = set()
    if feed_path.exists():
        feed_ids = {
            m["molecule_id"] for m in json.loads(feed_path.read_text(encoding="utf-8"))
        }
    targets = [m for m in data["molecules"] if m["molecule_id"] in feed_ids]
    if not targets:
        targets = sorted(
            data["molecules"], key=lambda m: m.get("score") or 0, reverse=True
        )[:10]

    clinical = reports.build_clinical(targets, data["molecules"], data["events_by_molecule"])
    (OUT / "clinical_report.md").write_text(clinical["markdown"], encoding="utf-8")
    (OUT / "clinical.json").write_text(
        json.dumps(clinical["rows"], ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    statistics = reports.build_statistics(data["events"], data["molecules"], data["slice"])
    (OUT / "statistics.json").write_text(
        json.dumps(statistics, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (OUT / "statistics_report.md").write_text(statistics["markdown"], encoding="utf-8")

    audit_result = audit.run_audit(
        data["events"], data["molecules"], data["run_report"], target_cohort
    )
    audit.save_audit(audit_result, OUT, OUT / "run_report.json")

    return {
        "slice": data["slice"],
        "clinical": clinical["rows"],
        "statistics": statistics,
        "audit": audit_result,
    }
