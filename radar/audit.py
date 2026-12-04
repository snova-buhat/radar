"""Аудит качества: пропуски, дубли, пересечения когорт, покрытие источников.

Считает по моделям проекта (`Event`, `Molecule`) и пишет собственные артефакты,
не перезаписывая `run_report.json` целиком.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .normalize import normalize_name
from .validation import BIOMARKER_GROUPS, condition_tokens

EVENT_FIELDS = ["molecule_id", "event_date", "source_url", "countries", "enrollment"]
MOLECULE_FIELDS = ["therapeutic_area", "max_phase", "conditions", "n_events"]


def _biomarker_group(token: str) -> str:
    up = token.upper()
    for group, members in BIOMARKER_GROUPS.items():
        if up in members:
            return group
    return up


def _extraction(event: dict[str, Any]) -> dict[str, Any]:
    value = event.get("extraction")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {}
    return value or {}


def _endpoints_missing(event: dict[str, Any]) -> bool:
    endpoints = _extraction(event).get("endpoints") or []
    return not endpoints or endpoints == ["unspecified"]


def _flags() -> dict[str, Any]:
    return {"count": 0, "share": 0.0, "examples": []}


def audit_events(events: list[dict[str, Any]]) -> dict[str, Any]:
    total = max(1, len(events))
    missing: dict[str, Any] = {}
    for field in EVENT_FIELDS:
        bad = [e for e in events if not e.get(field)]
        missing[field] = {
            "count": len(bad),
            "share": round(len(bad) / total, 3),
            "examples": [e.get("registry_id") for e in bad[:5]],
        }
    bad_endpoints = [e for e in events if _endpoints_missing(e)]
    missing["endpoints"] = {
        "count": len(bad_endpoints),
        "share": round(len(bad_endpoints) / total, 3),
        "examples": [e.get("registry_id") for e in bad_endpoints[:5]],
    }
    return missing


def audit_duplicates(
    events: list[dict[str, Any]], molecules: list[dict[str, Any]]
) -> dict[str, Any]:
    event_keys = Counter(
        (e.get("source"), e.get("registry_id"), e.get("molecule_id")) for e in events
    )
    event_dupes = [
        {"source": k[0], "registry_id": k[1], "molecule_id": k[2], "count": n}
        for k, n in event_keys.items()
        if n > 1
    ]

    by_name: dict[str, set[str]] = defaultdict(set)
    for m in molecules:
        name = m.get("display_name") or m.get("name") or ""
        if name:
            by_name[normalize_name(name)].add(m.get("molecule_id"))
    name_dupes = [
        {"normalized_name": name, "molecule_ids": sorted(ids)}
        for name, ids in by_name.items()
        if len(ids) > 1
    ]

    return {
        "event_level": {"count": len(event_dupes), "items": event_dupes[:10]},
        "molecule_level": {"count": len(name_dupes), "items": name_dupes[:10]},
    }


def _signature(molecule: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
    lines: set[str] = set()
    biomarkers: set[str] = set()
    for event in events:
        ext = _extraction(event)
        lines |= {str(x).lower() for x in (ext.get("line_of_therapy") or [])}
        biomarkers |= {_biomarker_group(str(x)) for x in (ext.get("biomarkers") or [])}
    return {
        "molecule_id": molecule.get("molecule_id"),
        "name": molecule.get("display_name") or molecule.get("name"),
        "area": molecule.get("therapeutic_area"),
        "lines": sorted(lines),
        "biomarkers": sorted(biomarkers),
        "conditions": sorted(condition_tokens(molecule.get("conditions") or [])),
    }


def audit_overlaps(
    molecules: list[dict[str, Any]],
    events_by_molecule: dict[str, list[dict[str, Any]]],
    threshold: float = 0.5,
    limit: int = 20,
    max_per_bucket: int = 400,
) -> list[dict[str, Any]]:
    """Пересечения когорт внутри одной линии, а не «все со всеми».

    Сравнение ограничено бакетом (направление, линия): это убирает квадратичный
    перебор на 9 тыс. молекул и оставляет только осмысленные пары.
    """
    sigs = [_signature(m, events_by_molecule.get(m["molecule_id"], [])) for m in molecules]
    sigs = [
        s
        for s in sigs
        if (s["lines"] or s["biomarkers"])
        and s["conditions"]
        and s["area"] not in {"other", ""}
        and "placebo" not in (s["name"] or "").lower()
    ]

    buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for sig in sigs:
        for line in sig["lines"] or ["_none"]:
            buckets[(sig["area"], line)].append(sig)

    seen: set[tuple[str, str]] = set()
    pairs = []
    for (area, line), items in buckets.items():
        items = items[:max_per_bucket]
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                key = tuple(sorted([a["molecule_id"], b["molecule_id"]]))
                if key in seen:
                    continue
                seen.add(key)
                shared_conditions = set(a["conditions"]) & set(b["conditions"])
                if not shared_conditions:
                    continue
                set_a, set_b = set(a["biomarkers"]), set(b["biomarkers"])
                shared = set_a & set_b
                union = set_a | set_b
                jaccard = len(shared) / len(union) if union else 0.0
                same_line = line != "_none"
                if jaccard < threshold and not (same_line and shared):
                    continue
                pairs.append(
                    {
                        "a": a["name"],
                        "b": b["name"],
                        "area": area,
                        "biomarker_jaccard": round(jaccard, 3),
                        "shared_biomarkers": sorted(shared),
                        "shared_conditions": sorted(shared_conditions)[:4],
                        "shared_lines": [line] if same_line else [],
                    }
                )
    pairs.sort(key=lambda x: x["biomarker_jaccard"], reverse=True)
    return pairs[:limit]


def audit_coverage(run_report: dict[str, Any] | None) -> dict[str, Any]:
    if not run_report:
        return {"status": "no_run_report", "sources": []}
    sources = []
    for sl in run_report.get("slices", []):
        for src in sl.get("sources", []):
            sources.append(
                {
                    "slice": sl.get("id") or sl.get("slice_id"),
                    "source": src.get("source"),
                    "status": src.get("status"),
                    "records": src.get("records"),
                }
            )
    return {"status": "ok", "sources": sources}


def run_audit(
    events: list[dict[str, Any]],
    molecules: list[dict[str, Any]],
    run_report: dict[str, Any] | None = None,
    target_cohort: dict[str, Any] | None = None,
) -> dict[str, Any]:
    events_by_molecule: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        events_by_molecule[event.get("molecule_id")].append(event)

    audit = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "target_cohort": target_cohort,
        "totals": {"events": len(events), "molecules": len(molecules)},
        "duplicates": audit_duplicates(events, molecules),
        "missing": {
            "events": audit_events(events),
            "molecules": {
                field: {
                    "count": sum(1 for m in molecules if not m.get(field)),
                    "share": round(
                        sum(1 for m in molecules if not m.get(field)) / max(1, len(molecules)), 3
                    ),
                }
                for field in MOLECULE_FIELDS
            },
        },
        "cohort_overlaps": audit_overlaps(molecules, events_by_molecule),
        "source_coverage": audit_coverage(run_report),
    }

    critical = {
        "event_duplicates_zero": audit["duplicates"]["event_level"]["count"] == 0,
        "event_date_complete": audit["missing"]["events"]["event_date"]["share"] == 0,
        "source_url_complete": audit["missing"]["events"]["source_url"]["share"] == 0,
        "endpoints_mostly_present": audit["missing"]["events"]["endpoints"]["share"] < 0.5,
    }
    advisory = {
        "molecule_name_duplicates_zero": audit["duplicates"]["molecule_level"]["count"] == 0,
    }
    audit["checks"] = {**critical, **advisory}
    audit["critical_checks"] = list(critical)
    audit["all_passed"] = all(critical.values())
    audit["advisory_passed"] = all(advisory.values())
    return audit


def render_report(audit: dict[str, Any]) -> str:
    lines = ["# Отчёт о проверке качества", ""]
    lines.append(f"Сформирован: {audit['generated_at']}")
    lines.append(
        f"Событий: {audit['totals']['events']} · молекул: {audit['totals']['molecules']}"
    )
    lines.append("")
    lines.append("## Проверки")
    lines.append("| Проверка | Тип | Результат |")
    lines.append("|---|---|---|")
    critical = set(audit.get("critical_checks", []))
    for name, ok in audit["checks"].items():
        kind = "критичная" if name in critical else "рекомендательная"
        lines.append(f"| {name} | {kind} | {'OK' if ok else 'замечание'} |")
    lines.append("")
    lines.append("## Пропуски в событиях")
    lines.append("| Поле | Пропущено | Доля |")
    lines.append("|---|---|---|")
    for field, stat in audit["missing"]["events"].items():
        lines.append(f"| {field} | {stat['count']} | {stat['share']:.1%} |")
    lines.append("")
    dup = audit["duplicates"]
    lines.append(
        f"## Дубли\n- событий: {dup['event_level']['count']}\n- молекул с одинаковым именем: "
        f"{dup['molecule_level']['count']}"
    )
    lines.append("")
    lines.append("## Пересечения когорт")
    if audit["cohort_overlaps"]:
        lines.append("| A | B | Jaccard | Общие биомаркеры | Общие нозологии | Общие линии |")
        lines.append("|---|---|---|---|---|---|")
        for p in audit["cohort_overlaps"]:
            lines.append(
                f"| {p['a']} | {p['b']} | {p['biomarker_jaccard']} | "
                f"{', '.join(p['shared_biomarkers']) or '—'} | "
                f"{', '.join(p.get('shared_conditions', [])) or '—'} | "
                f"{', '.join(p['shared_lines']) or '—'} |"
            )
    else:
        lines.append("Пересечений выше порога не найдено.")
    lines.append("")
    lines.append("## Покрытие источников")
    for src in audit["source_coverage"]["sources"]:
        lines.append(
            f"- {src['slice']} · {src['source']}: {src['status']} ({src['records']} записей)"
        )
    return "\n".join(lines)


def save_audit(
    audit: dict[str, Any],
    out_dir: Path,
    run_report_path: Path | None = None,
) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "quality_audit.json"
    md_path = out_dir / "QUALITY.md"
    json_path.write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_report(audit), encoding="utf-8")

    if run_report_path and run_report_path.exists():
        report = json.loads(run_report_path.read_text(encoding="utf-8"))
        report["quality_audit"] = audit
        run_report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return {"json": json_path, "markdown": md_path}
