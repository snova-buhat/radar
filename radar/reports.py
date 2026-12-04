"""Три отчёта: клиническая валидация, общая статистика, качество.

Отчёты — markdown-артефакты для защиты; данные для графа отдаются отдельным JSON.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Any

from . import validation
from .models import AREA_LABELS, MODALITY_LABELS, PHASE_LABELS


def _extraction(event: dict[str, Any]) -> dict[str, Any]:
    value = event.get("extraction")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {}
    return value or {}


def infer_cohort(molecule: dict[str, Any], events: list[dict[str, Any]]) -> validation.TargetCohort:
    biomarkers: Counter[str] = Counter()
    lines: Counter[str] = Counter()
    for event in events:
        ext = _extraction(event)
        biomarkers.update(str(b).upper() for b in (ext.get("biomarkers") or []))
        lines.update(str(x).lower() for x in (ext.get("line_of_therapy") or []))
    return validation.TargetCohort(
        label=f"{molecule.get('display_name')}: автоопределение по исследованиям",
        area=molecule.get("therapeutic_area", ""),
        line=lines.most_common(1)[0][0] if lines else None,
        biomarkers=tuple(b for b, _ in biomarkers.most_common(3)),
        metastatic=None,
    )


def build_clinical(
    targets: list[dict[str, Any]],
    all_molecules: list[dict[str, Any]],
    events_by_molecule: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    rows = []
    for molecule in targets:
        events = events_by_molecule.get(molecule["molecule_id"], [])
        cohort = infer_cohort(molecule, events)
        result = validation.validate_molecule(molecule, events, cohort)
        result["competitors"] = validation.select_competitors(
            molecule, all_molecules, events_by_molecule, cohort
        )
        rows.append(result)
    return {"rows": rows, "markdown": _render_clinical(rows)}


def _render_clinical(rows: list[dict[str, Any]]) -> str:
    lines = ["# Отчёт по клинической валидации", ""]
    lines.append(
        "Когорта для каждой молекулы определяется автоматически по её же исследованиям. "
        "Это проверка внутренней согласованности, а не замена клинической экспертизы."
    )
    lines.append("")
    for row in rows:
        lines.append(f"## {row['molecule']} — {row['verdict']}")
        lines.append(f"{row['note']}. Когорта: {row['cohort']['label']}.")
        lines.append("")
        lines.append("| Исследование | Фаза | N | Вердикт | Причины и предупреждения |")
        lines.append("|---|---|---|---|---|")
        for t in row["trials"]:
            reasons = "; ".join(t["reasons"] + t["warnings"]) or "—"
            lines.append(
                f"| {t['registry_id']} | {t['phase'] or '—'} | {t['enrollment'] or '—'} "
                f"| {t['verdict']} | {reasons} |"
            )
        if row["competitors"]:
            lines.append("")
            lines.append("Конкуренты в той же линии:")
            for c in row["competitors"]:
                shared = ", ".join(c["shared_biomarkers"]) or "—"
                conds = ", ".join(c.get("shared_conditions", [])) or "—"
                lines.append(
                    f"- {c['name']} (фаза {c['max_phase']}, нозологии: {conds}, "
                    f"биомаркеры: {shared}, та же линия: {'да' if c['same_line'] else 'нет'})"
                )
        lines.append("")
    return "\n".join(lines)


def build_statistics(
    events: list[dict[str, Any]],
    molecules: list[dict[str, Any]],
    slice_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    areas: Counter[str] = Counter()
    phases: Counter[str] = Counter()
    modalities: Counter[str] = Counter()
    countries: Counter[str] = Counter()
    for event in events:
        areas[event.get("therapeutic_area")] += 1
        phases[event.get("phase")] += 1
        modalities[event.get("modality")] += 1
        for country in event.get("countries") or []:
            countries[country] += 1

    by_phase = Counter(m.get("max_phase") for m in molecules)

    nodes = [{"id": "root", "label": "Радар", "type": "root"}]
    edges = []
    for area, count in areas.most_common(10):
        nodes.append({"id": f"area:{area}", "label": AREA_LABELS.get(area, area), "type": "area", "value": count})
        edges.append({"source": "root", "target": f"area:{area}", "value": count})

    top_molecules = sorted(molecules, key=lambda m: (m.get("score") is None, -(m.get("score") or 0), m.get("molecule_id", "")))[:20]
    for mol in top_molecules:
        node_id = f"mol:{mol['molecule_id']}"
        nodes.append(
            {
                "id": node_id,
                "label": mol.get("display_name"),
                "type": "molecule",
                "value": mol.get("score"),
                "phase": mol.get("max_phase"),
            }
        )
        edges.append({"source": f"area:{mol.get('therapeutic_area')}", "target": node_id, "value": 1})

    funnel = [
        {"phase": phase, "label": PHASE_LABELS.get(phase, phase), "molecules": count}
        for phase, count in sorted(by_phase.items(), key=lambda kv: PHASE_LABELS.get(kv[0], ""))
    ]

    payload = {
        "slice": slice_meta or {},
        "totals": {"events": len(events), "molecules": len(molecules)},
        "by_area": dict(areas.most_common()),
        "by_phase": dict(phases.most_common()),
        "by_modality": dict(modalities.most_common()),
        "top_countries": dict(countries.most_common(12)),
        "molecules_by_max_phase": funnel,
        "graph": {"nodes": nodes, "edges": edges},
    }
    payload["markdown"] = _render_statistics(payload)
    return payload


def _render_statistics(data: dict[str, Any]) -> str:
    sl = data.get("slice") or {}
    lines = ["# Отчёт по общей статистике", ""]
    if sl:
        lines.append(f"Срез: {sl.get('label', '')} · {sl.get('cutoff', '')}")
        lines.append("")
    lines.append(f"Событий: {data['totals']['events']} · молекул: {data['totals']['molecules']}")
    lines.append("")
    lines.append("## Направления")
    lines.append("| Направление | События |")
    lines.append("|---|---|")
    for area, count in data["by_area"].items():
        lines.append(f"| {AREA_LABELS.get(area, area)} | {count} |")
    lines.append("")
    lines.append("## Фазы")
    lines.append("| Фаза | События |")
    lines.append("|---|---|")
    for phase, count in data["by_phase"].items():
        lines.append(f"| {PHASE_LABELS.get(phase, phase)} | {count} |")
    lines.append("")
    lines.append("## Модальности")
    lines.append("| Модальность | События |")
    lines.append("|---|---|")
    for mod, count in data["by_modality"].items():
        lines.append(f"| {MODALITY_LABELS.get(mod, mod)} | {count} |")
    lines.append("")
    lines.append("## Воронка молекул по максимальной фазе")
    lines.append("| Фаза | Молекул |")
    lines.append("|---|---|")
    for row in data["molecules_by_max_phase"]:
        lines.append(f"| {row['label']} | {row['molecules']} |")
    lines.append("")
    lines.append("## Топ стран проведения")
    for country, count in data["top_countries"].items():
        lines.append(f"- {country}: {count}")
    lines.append("")
    lines.append(
        "Данные для графа: `out/statistics.json → graph` (узлы: направления и топ-20 молекул, "
        "рёбра: вложенность)."
    )
    return "\n".join(lines)
