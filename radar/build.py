"""Сборка среза: источник -> события -> молекулы."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pandas as pd

from . import classify
from .catalog_quality import classify_candidate
from .config import CLEAN
from .extract import extract_parameters
from .models import Event, Molecule, utc_now
from .normalize import (
    AliasRegistry,
    display_name,
    is_drug_class,
    is_excluded,
    is_plausible_molecule,
    normalize_name,
)
from .sources import SourceResult, to_event_rows

LEAD_TYPES = {"DRUG", "BIOLOGICAL", "GENETIC", "COMBINATION"}
LEAD_BLOCK = {"DEVICE", "PROCEDURE", "BEHAVIORAL", "DIETARY_SUPPLEMENT", "OTHER"}
PHASE_ORDER = {"n/a": 0, "e1": 1, "1": 2, "1/2": 3, "2": 4, "2/3": 5, "3": 6, "4": 7}


def _lead_intervention(interventions: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Ведущая молекула исследования.

    Устройства, процедуры и поведенческие интервенции кандидатами не считаются:
    кейс — про молекулы и клеточные продукты. Они остаются в графе компараторов.
    """
    for item in interventions:
        itype = (item.get("type") or "").upper()
        norm = normalize_name(item.get("name", ""))
        if not norm or is_excluded(norm) or is_drug_class(norm):
            continue
        candidate = classify_candidate(item)
        if not is_plausible_molecule(item.get("name", "")) and not (candidate['is_combination'] and candidate['status']=='confirmed_rule_based'):
            continue
        if itype in LEAD_BLOCK:
            continue
        if itype in LEAD_TYPES:
            return item
    return None


def build_events(
    slice_id: str,
    results: list[SourceResult],
    registry: AliasRegistry,
) -> tuple[pd.DataFrame, list[Event]]:
    events: list[Event] = []
    seen: set[tuple[str, str]] = set()

    for result in results:
        for record in result.records:
            row = to_event_rows(record) if "protocolSection" in record else record
            if not row.get("registry_id"):
                continue
            if (row.get("study_type") or "").upper() != "INTERVENTIONAL":
                continue
            lead = _lead_intervention(row.get("interventions", []))
            if not lead:
                continue

            area, area_evidence = classify.classify_area(
                row.get("conditions", []), row.get("title", ""), row.get("summary", "")
            )
            names = [i.get("name", "") for i in row.get("interventions", [])]
            classification = classify_candidate(lead)
            modality = classification['modality']
            modality_evidence = classification['evidence']
            resolution = registry.resolve(
                lead["name"], lead.get("other_names", []) + [lead.get("name", "")], area,
                allow_fuzzy=True,
                is_combination=classification['is_combination'],
            )
            registry.set_area(resolution.molecule_id, area)

            key = (result.source, row["registry_id"], resolution.molecule_id)
            if key in seen:
                continue
            seen.add(key)

            extraction = extract_parameters(
                title=row.get("title", ""),
                summary=row.get("summary", ""),
                eligibility=row.get("eligibility", ""),
                primary_outcome=row.get("primary_outcome", ""),
                interventions=names,
                design=row.get("design", {}) or {},
                condition_text=" ".join(row.get("conditions", [])),
            )
            extraction["area_evidence"] = area_evidence
            extraction["modality_evidence"] = modality_evidence
            extraction["title"] = row.get("title", "")
            extraction['candidate_classification'] = classification
            extraction['lineage'] = {'original_name':lead['name'],'interventions':row.get('interventions',[]),
                'registry_id':row['registry_id'],'source':result.source,'source_url':row.get('source_url',''),
                'resolution_rule':resolution.matched_by,'resolution_key':normalize_name(lead['name']),
                'identity_confidence':'derived_exact_or_code' if resolution.matched_by in {'exact','alias','cache'} else 'unreviewed_name'}
            extraction['site_geography'] = {'countries':row.get('countries',[]),
                'origin':('protocolSection.contactsLocationsModule.locations.country' if result.source=='clinicaltrials_gov'
                          else 'manual_import_countries'),
                'source':result.source,'source_url':row.get('source_url',''),
                'sponsor_country':row.get('sponsor_country'),'export_country':row.get('export_country'),
                'retrieved_at':result.fetched_at}
            extraction["comparators"] = [
                display_name(n)
                for n in names
                if normalize_name(n) != normalize_name(lead["name"])
                and not is_excluded(normalize_name(n))
            ][:6]

            retrieved = result.fetched_at or utc_now()
            events.append(
                Event(
                    event_id=f"{result.source}:{row['registry_id']}:{row.get('event_date') or 'nd'}",
                    source=result.source,
                    registry_id=row["registry_id"],
                    molecule_id=resolution.molecule_id,
                    molecule_name=resolution.canonical,
                    molecule_aliases=resolution.aliases,
                    title=row.get("title", ""),
                    therapeutic_area=area,
                    modality=modality,
                    phase=classify.normalize_phase(row.get("phases")),
                    status=row.get("status", "") or "UNKNOWN",
                    sponsor=row.get("sponsor", ""),
                    sponsor_class=row.get("sponsor_class", ""),
                    conditions=row.get("conditions", []),
                    countries=row.get("countries", []),
                    enrollment=row.get("enrollment"),
                    start_date=row.get("start_date"),
                    primary_completion_date=row.get("primary_completion_date"),
                    event_date=row.get("event_date"),
                    posted_date=row.get("posted_date"),
                    retrieved_at=retrieved,
                    source_url=row.get("source_url", ""),
                    provenance=("manual_export" if result.status in {"loaded", "invalid"} and result.coverage_type == "national_registry_manual_export" else result.status),
                    extraction=extraction,
                    raw_ref=f"data/raw/{slice_id}",
                )
            )

    df = pd.DataFrame([e.to_dict() for e in events])
    return df, events


def aggregate_molecules(events: list[Event]) -> list[Molecule]:
    buckets: dict[str, list[Event]] = {}
    for ev in events:
        buckets.setdefault(ev.molecule_id, []).append(ev)

    molecules: list[Molecule] = []
    for mol_id, group in buckets.items():
        names = Counter(e.molecule_name for e in group)
        display = names.most_common(1)[0][0]
        area = Counter(e.therapeutic_area for e in group).most_common(1)[0][0]
        modality = Counter(e.modality for e in group).most_common(1)[0][0]
        if len({e.modality for e in group})>1:
            modality='uncertain'
        phase = max((e.phase for e in group), key=lambda p: PHASE_ORDER.get(p, 0))
        country_counts: Counter[str] = Counter()
        for e in group:
            for c in e.countries:
                country_counts[c] += 1
        aliases: set[str] = set()
        for e in group:
            aliases.update(e.molecule_aliases)
        conditions: Counter[str] = Counter()
        for e in group:
            for c in e.conditions:
                conditions[c] += 1
        dates = sorted(d for d in (e.event_date for e in group) if d)
        molecules.append(
            Molecule(
                molecule_id=mol_id,
                display_name=display,
                aliases=sorted(aliases),
                therapeutic_area=area,
                modality=modality,
                max_phase=phase,
                n_events=len({e.registry_id for e in group}),
                n_trials_by_country=dict(country_counts.most_common(8)),
                sponsors=sorted({e.sponsor for e in group if e.sponsor})[:5],
                sponsor_classes=sorted({e.sponsor_class for e in group if e.sponsor_class}),
                conditions=[c for c, _ in conditions.most_common(5)],
                first_event_date=dates[0] if dates else None,
                last_event_date=dates[-1] if dates else None,
                statuses=dict(Counter(e.status for e in group)),
                events=sorted({e.registry_id for e in group}),
            )
        )
    return molecules


def save_slice(
    slice_id: str,
    events: list[Event],
    molecules: list[Molecule],
    meta: dict[str, Any],
) -> None:
    out = CLEAN / slice_id
    out.mkdir(parents=True, exist_ok=True)

    rows = []
    for e in events:
        row = e.to_dict()
        row["conditions"] = "; ".join(row["conditions"])
        row["countries"] = "; ".join(row["countries"])
        row["molecule_aliases"] = "; ".join(row["molecule_aliases"])
        row["extraction"] = json.dumps(row["extraction"], ensure_ascii=False)
        rows.append(row)
    pd.DataFrame(rows).to_csv(out / "events.csv", index=False)

    mol_rows = []
    for m in molecules:
        row = m.to_dict()
        row["aliases"] = "; ".join(row["aliases"])
        row["n_trials_by_country"] = json.dumps(row["n_trials_by_country"], ensure_ascii=False)
        row["sponsors"] = "; ".join(row["sponsors"])
        row["statuses"] = json.dumps(row["statuses"], ensure_ascii=False)
        row["events"] = "; ".join(row["events"])
        row["delta"] = json.dumps(row["delta"], ensure_ascii=False)
        row["score_breakdown"] = json.dumps(row["score_breakdown"], ensure_ascii=False)
        row["data_gaps"] = "; ".join(row["data_gaps"])
        mol_rows.append(row)
    pd.DataFrame(mol_rows).to_csv(out / "molecules.csv", index=False)

    (out / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def coverage(events: list[Event]) -> dict[str, Any]:
    """Покрытие по площадкам: где физически идут исследования."""
    countries: Counter[str] = Counter()
    with_us = with_jp = with_cn = 0
    areas: Counter[str] = Counter()
    modalities: Counter[str] = Counter()
    for e in events:
        for c in e.countries:
            countries[c] += 1
        with_us += "United States" in e.countries
        with_jp += "Japan" in e.countries
        with_cn += "China" in e.countries
        areas[e.therapeutic_area] += 1
        modalities[e.modality] += 1
    return {
        "studies": len(events),
        "with_us_site": with_us,
        "with_jp_site": with_jp,
        "with_cn_site": with_cn,
        "top_countries": dict(countries.most_common(12)),
        "by_area": dict(areas.most_common()),
        "by_modality": dict(modalities.most_common()),
    }
