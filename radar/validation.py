"""Клиническая валидация: сопоставимость исследований и конкуренты в той же линии.

Работает на моделях проекта: `Event` (dict) + поле `extraction`, а не на выдуманных
колонках. Вердикт выносится по каждому исследованию, а не «в среднем по молекуле».
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .normalize import normalize_name

STANDARD_ENDPOINTS = {"overall_survival", "progression_free", "response_rate"}

# HRR — не один биомаркер, а группа. Сравнение идёт по пересечению групп.
BIOMARKER_GROUPS = {
    "HRR": {"BRCA1", "BRCA2", "ATM", "CDK12", "CHEK2", "PALB2", "RAD51C", "RAD51D"},
    "BRCA": {"BRCA1", "BRCA2"},
}

PHASE_RANK = {"n/a": 0, "e1": 1, "1": 2, "1/2": 3, "2": 4, "2/3": 5, "3": 6, "4": 7}

LINE_ALIASES = {
    "1l": "first_line",
    "first_line": "first_line",
    "first-line": "first_line",
    "2l": "second_line",
    "second_line": "second_line",
    "post_arpi": "post_arpi",
    "after_arpi": "post_arpi",
    "post_docetaxel": "post_docetaxel",
    "3l": "third_line_plus",
}


@dataclass(frozen=True)
class TargetCohort:
    label: str
    area: str
    line: str | None = None
    biomarkers: tuple[str, ...] = ()
    metastatic: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "area": self.area,
            "line": self.line,
            "biomarkers": list(self.biomarkers),
            "metastatic": self.metastatic,
        }


@dataclass
class TrialVerdict:
    registry_id: str
    verdict: str  # comparable | partial | not_comparable | insufficient_data
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    biomarkers: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)
    endpoints: list[str] = field(default_factory=list)
    phase: str | None = None
    enrollment: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "registry_id": self.registry_id,
            "verdict": self.verdict,
            "reasons": self.reasons,
            "warnings": self.warnings,
            "biomarkers": self.biomarkers,
            "lines": self.lines,
            "endpoints": self.endpoints,
            "phase": self.phase,
            "enrollment": self.enrollment,
        }


def _extraction(event: dict[str, Any]) -> dict[str, Any]:
    value = event.get("extraction")
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {}
    return value or {}


def _expand_biomarkers(tokens: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for token in tokens:
        up = str(token).upper().strip()
        if not up:
            continue
        out.add(up)
        out |= BIOMARKER_GROUPS.get(up, set())
    return out


def _line_set(values: Iterable[str]) -> set[str]:
    out = set()
    for value in values or []:
        key = str(value).lower().strip()
        out.add(LINE_ALIASES.get(key, key))
    return out


def _is_metastatic(text: str) -> bool | None:
    low = text.lower()
    if re.search(r"\bmcrpc\b|\bmhspc\b|\bmetastatic\b|\bm1\b|метастат", low):
        return True
    if re.search(r"\bnmcrpc\b|\bm0\b|локализован|locali[sz]ed|non-metastatic", low):
        return False
    return None


def validate_trial(
    event: dict[str, Any], cohort: TargetCohort
) -> TrialVerdict:
    ext = _extraction(event)
    trial_biomarkers = _expand_biomarkers(ext.get("biomarkers") or [])
    trial_lines = _line_set(ext.get("line_of_therapy") or [])
    endpoints = [str(e) for e in (ext.get("endpoints") or [])]

    reasons: list[str] = []
    warnings: list[str] = []

    if cohort.line:
        want = LINE_ALIASES.get(cohort.line, cohort.line)
        if trial_lines and want not in trial_lines:
            reasons.append(f"LINE_MISMATCH: {sorted(trial_lines)} vs {want}")
        elif not trial_lines:
            warnings.append("LINE_NOT_REPORTED")

    if cohort.biomarkers:
        wanted = _expand_biomarkers(cohort.biomarkers)
        if not trial_biomarkers:
            warnings.append("BIOMARKER_NOT_REPORTED")
        elif not (wanted & trial_biomarkers):
            reasons.append(
                f"BIOMARKER_MISMATCH: {sorted(trial_biomarkers)} vs {sorted(wanted)}"
            )

    if cohort.metastatic is True:
        flag = _is_metastatic(
            " ".join(
                [
                    str(event.get("title") or ""),
                    " ".join(event.get("conditions") or []),
                ]
            )
        )
        if flag is False:
            reasons.append("NOT_METASTATIC")
        elif flag is None:
            warnings.append("METASTATIC_NOT_STATED")

    standard = [e for e in endpoints if e in STANDARD_ENDPOINTS]
    if not standard:
        warnings.append("ENDPOINT_NOT_STANDARD")

    if not event.get("enrollment"):
        warnings.append("MISSING_ENROLLMENT")

    verdict = "not_comparable" if reasons else ("partial" if warnings else "comparable")
    return TrialVerdict(
        registry_id=str(event.get("registry_id") or event.get("id") or ""),
        verdict=verdict,
        reasons=reasons,
        warnings=warnings,
        biomarkers=sorted(trial_biomarkers),
        lines=sorted(trial_lines),
        endpoints=endpoints,
        phase=event.get("phase"),
        enrollment=event.get("enrollment"),
    )


def validate_molecule(
    molecule: dict[str, Any],
    events: list[dict[str, Any]],
    cohort: TargetCohort,
) -> dict[str, Any]:
    """Вердикт по молекуле: не хуже, чем лучший сопоставимый набор исследований."""
    trials = [validate_trial(e, cohort) for e in events]
    counts = {k: sum(1 for t in trials if t.verdict == k) for k in
              ("comparable", "partial", "not_comparable", "insufficient_data")}

    if not trials:
        verdict, note = "insufficient_data", "Нет исследований для этой молекулы"
    elif counts["comparable"]:
        verdict = "comparable" if counts["not_comparable"] == 0 else "partial"
        note = "Есть сопоставимые исследования"
    elif counts["partial"]:
        verdict, note = "partial", "Сопоставимость ограничена: не хватает данных"
    else:
        verdict, note = "not_comparable", "Ни одно исследование не соответствует когорте"

    return {
        "molecule_id": molecule.get("molecule_id"),
        "molecule": molecule.get("display_name") or molecule.get("name"),
        "cohort": cohort.to_dict(),
        "verdict": verdict,
        "is_comparable": verdict == "comparable",
        "note": note,
        "counts": counts,
        "trials": [t.to_dict() for t in trials],
    }


STOP_CONDITION_WORDS = {
    "cancer", "carcinoma", "disease", "patients", "with", "therapy", "advanced",
    "metastatic", "solid", "tumor", "tumour", "study", "treatment", "adult",
    "healthy", "participants", "volunteers", "subjects", "multiple", "dose",
    "escalation", "single", "ascending", "safety", "tolerability",
}


def condition_tokens(conditions: Iterable[str]) -> set[str]:
    tokens: set[str] = set()
    for condition in conditions or []:
        for token in re.findall(r"[a-zа-яё0-9]+", str(condition).lower()):
            if len(token) >= 4 and token not in STOP_CONDITION_WORDS:
                tokens.add(token)
    return tokens


def select_competitors(
    molecule: dict[str, Any],
    molecules: list[dict[str, Any]],
    events_by_molecule: dict[str, list[dict[str, Any]]],
    cohort: TargetCohort,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Конкуренты: то же направление, пересечение нозологии и линии/биомаркеров."""
    target_biomarkers = _expand_biomarkers(cohort.biomarkers)
    target_conditions = condition_tokens(molecule.get("conditions") or [])
    target_phase = PHASE_RANK.get(str(molecule.get("max_phase")), 0)
    scored = []

    for other in molecules:
        if other.get("molecule_id") == molecule.get("molecule_id"):
            continue
        if other.get("therapeutic_area") != molecule.get("therapeutic_area"):
            continue

        other_conditions = condition_tokens(other.get("conditions") or [])
        shared_conditions = target_conditions & other_conditions
        if not target_conditions or not other_conditions or not shared_conditions:
            continue

        best = None
        for event in events_by_molecule.get(other["molecule_id"], []):
            verdict = validate_trial(event, cohort)
            shared = target_biomarkers & set(verdict.biomarkers)
            line_ok = bool(set(verdict.lines) & _line_set([cohort.line])) if cohort.line else False
            if not shared and not line_ok:
                continue
            score = 2.0 * line_ok + 2.0 * (
                len(shared) / max(1, len(target_biomarkers | set(verdict.biomarkers)))
            )
            score += 0.5 * (
                len(shared_conditions) / max(1, len(target_conditions | other_conditions))
            )
            score += 0.2 * (1 - abs(PHASE_RANK.get(other.get("max_phase"), 0) - target_phase) / 7)
            if best is None or score > best["score"]:
                best = {
                    "molecule_id": other["molecule_id"],
                    "name": other.get("display_name"),
                    "max_phase": other.get("max_phase"),
                    "score": round(score, 3),
                    "shared_biomarkers": sorted(shared),
                    "shared_conditions": sorted(shared_conditions),
                    "same_line": line_ok,
                    "registry_id": verdict.registry_id,
                }
        if best:
            scored.append(best)

    return sorted(scored, key=lambda x: x["score"], reverse=True)[:limit]


# --- адаптер для справочника РПЖ -----------------------------------------

BIOMARKER_RE = re.compile(r"\b(BRCA1|BRCA2|BRCA|ATM|HRR|CDK12|CHEK2|PALB2)\b", re.I)


def parse_population(text: str) -> dict[str, Any]:
    low = (text or "").lower()
    biomarkers = sorted({m.group(1).upper() for m in BIOMARKER_RE.finditer(text or "")})
    if re.search(r"brca\s*1?\s*/\s*2", low):
        biomarkers = sorted(set(biomarkers) | {"BRCA1", "BRCA2"})
    line = None
    if re.search(r"после arpi|after arpi|post-arpi|прогрессия на", low):
        line = "post_arpi"
    elif re.search(r"1-я линия|первая линия|first-line|1l\b", low):
        line = "first_line"
    elif re.search(r"2-я линия|second-line|2l\b", low):
        line = "second_line"
    elif re.search(r"доцетаксел|docetaxel", low):
        line = "post_docetaxel"
    metastatic = None
    if re.search(r"mcrpc|mhspc|метастат", low):
        metastatic = True
    return {"biomarkers": biomarkers, "line": line, "metastatic": metastatic}


def validate_trial_rows(
    rows: list[dict[str, Any]], cohort: TargetCohort
) -> list[dict[str, Any]]:
    """Валидация строк справочника РПЖ, где признаки записаны текстом."""
    out = []
    for row in rows:
        features = parse_population(str(row.get("population") or ""))
        event = {
            "registry_id": row.get("id"),
            "title": row.get("name"),
            "conditions": [row.get("population") or ""],
            "phase": row.get("phase"),
            "enrollment": row.get("n"),
            "extraction": {
                "biomarkers": features["biomarkers"],
                "line_of_therapy": [features["line"]] if features["line"] else [],
                "endpoints": ["progression_free"],
            },
        }
        out.append(validate_trial(event, cohort).to_dict())
    return out


def render_report(rows: list[dict[str, Any]]) -> str:
    lines = ["# Отчёт по клинической валидации", ""]
    for row in rows:
        lines.append(f"## {row['molecule']} — {row['verdict']}")
        lines.append(f"Когорта: {row['cohort']['label']} · {row['note']}")
        lines.append("")
        lines.append("| Исследование | Фаза | N | Вердикт | Причины |")
        lines.append("|---|---|---|---|---|")
        for t in row["trials"]:
            reasons = "; ".join(t["reasons"] + t["warnings"]) or "—"
            lines.append(
                f"| {t['registry_id']} | {t['phase'] or '—'} | {t['enrollment'] or '—'} "
                f"| {t['verdict']} | {reasons} |"
            )
        lines.append("")
    return "\n".join(lines)
