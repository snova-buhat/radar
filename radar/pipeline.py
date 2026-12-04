"""Оркестрация полного прохода радара."""

from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from . import sources
from .build import aggregate_molecules, build_events, coverage, save_slice
from .config import DOSSIERS, OUT, ensure_dirs, load_config
from .diff import diff_slices
from .dossier import build_dossier, render_markdown
from .market import compute, defaults_for
from .models import Molecule, SliceMeta, utc_now
from .normalize import AliasRegistry, is_code_like, normalize_name, write_merge_log
from .russian import RussianData
from .score import score_molecules
from .market_comparison import build_market_comparison


@dataclass
class SliceBundle:
    meta: SliceMeta
    events: list
    molecules: list[Molecule]
    frame: pd.DataFrame
    coverage: dict[str, Any]


def build_slice(slice_id: str, cfg: dict[str, Any], registry: AliasRegistry, fetch: bool = True) -> SliceBundle:
    sc = next(s for s in cfg["slices"] if s["id"] == slice_id)
    window = cfg["window"]
    results = []

    ct = None
    if fetch:
        ct = sources.fetch_slice(
            slice_id,
            window_start=window["start_date"],
            cutoff=sc["cutoff"],
            phases=cfg["phases"],
            page_size=cfg["page_size"],
            max_pages=cfg["max_pages_per_slice"],
        )
    else:
        ct = sources.load_raw_slice(slice_id)
        if ct is None:
            raise RuntimeError(
                f"Нет локального снимка для среза {slice_id}. Запустите fetch или используйте --fetch."
            )
    results.append(ct)

    jp = sources.load_jp(probe=fetch)
    results.append(jp)
    cn = sources.load_cn()
    results.append(cn)

    frame, events = build_events(slice_id, results, registry)
    molecules = aggregate_molecules(events)

    meta = SliceMeta(
        slice_id=slice_id,
        label=sc["label"],
        cutoff=sc["cutoff"],
        built_at=utc_now(),
        window_start=window["start_date"],
        window_end=window["end_date"],
        sources=[r.to_status() for r in results],
        counts={
            "events": len(events),
            "molecules": len(molecules),
            "raw_records": sum(len(r.records) for r in results),
        },
    )
    cov = coverage(events)
    cov["source_coverage"] = {
        r.source: {
            "status": r.status,
            "loaded_records": len(r.records),
            "rejected_records": r.rejected_records,
            "updated_at": r.fetched_at,
            "reason": r.note,
            "coverage_type": r.coverage_type,
        }
        for r in results
    }
    cov["international_site_counts_not_national_coverage"] = {
        "JP": cov.get("with_jp_site", 0), "CN": cov.get("with_cn_site", 0),
    }
    save_slice(slice_id, events, molecules, meta.to_dict() | {"coverage": cov})
    return SliceBundle(meta=meta, events=events, molecules=molecules, frame=frame, coverage=cov)


def run(
    slice_ids: list[str] | None = None,
    fetch: bool = True,
    feed_size: int | None = None,
    dossier_size: int | None = None,
) -> dict[str, Any]:
    ensure_dirs()
    cfg = load_config()
    slice_ids = slice_ids or [s["id"] for s in cfg["slices"]]
    feed_size = feed_size or cfg["feed_size"]
    dossier_size = dossier_size or cfg["dossier_size"]
    started = time.time()

    # Versioned derived registry prevents historic fuzzy mappings contaminating the new run.
    # Raw snapshots and legacy registry remain unchanged; exact IDs are deterministic.
    from .config import DATA
    registry = AliasRegistry(DATA / 'alias_registry_v2.json', load_existing=False)
    bundles: dict[str, SliceBundle] = {}
    for sid in slice_ids:
        bundles[sid] = build_slice(sid, cfg, registry, fetch=fetch)

    write_merge_log(registry, DATA / 'dedup_log_v2.json')
    registry.save()

    slice_a, slice_b = slice_ids[0], slice_ids[-1]
    a, b = bundles[slice_a], bundles[slice_b]

    diff = diff_slices(slice_a, slice_b, a.molecules, b.molecules, a.events, b.events)

    # Только реальные выгрузки: нет grls.json — компонента РФ станет None и пробелом.
    ru = RussianData()
    areas = {m.therapeutic_area for bundle in bundles.values() for m in bundle.molecules}
    ru_access = ru.ru_access_view(areas)
    market_seed = _load_json("data/market_seed.json")

    for bundle in bundles.values():
        score_molecules(bundle.molecules, bundle.events, cfg, ru_access)
        save_slice(
            bundle.meta.slice_id,
            bundle.events,
            bundle.molecules,
            bundle.meta.to_dict() | {"coverage": bundle.coverage},
        )

    feed = select_feed(b.molecules, feed_size)
    events_by_mol: dict[str, list] = {}
    for e in b.events:
        events_by_mol.setdefault(e.molecule_id, []).append(e)

    market_by_mol: dict[str, dict[str, Any]] = {}
    for mol in feed:
        assumptions = defaults_for(mol.therapeutic_area, market_seed)
        market_by_mol[mol.molecule_id] = compute(assumptions, cfg["market"]["scenario_multipliers"])

    dossiers = []
    DOSSIERS.mkdir(parents=True, exist_ok=True)
    for mol in feed[:dossier_size]:
        dossier = build_dossier(
            mol, events_by_mol.get(mol.molecule_id, []), market_by_mol[mol.molecule_id], ru_access
        )
        filename = f"{_slug(mol.display_name)}.md"
        dossier["file"] = f"out/dossiers/{filename}"
        dossiers.append(dossier)
        (DOSSIERS / filename).write_text(render_markdown(dossier), encoding="utf-8")

    report = build_report(cfg, list(bundles.values()), registry, diff, feed, time.time() - started, feed_size)
    latest=b.events
    classifications=[e.extraction.get('candidate_classification',{}) for e in latest]
    lineage=[e.extraction.get('lineage',{}) for e in latest]
    from collections import Counter
    counts=Counter(c.get('status','legacy_unknown') for c in classifications)
    review_pairs=registry.review_pairs
    for pair in review_pairs:
        pair['records']=[x for x in lineage if x.get('original_name')==pair['primary']]
    report['catalog_quality']={
        'small_molecule_records':sum(c.get('modality')=='small_molecule' for c in classifications),
        'small_molecule_combinations':sum(c.get('modality')=='small_molecule' and c.get('is_combination') for c in classifications),
        'uncertain_records':counts['uncertain'],'excluded_records':counts['excluded'],
        'excluded_other':sum(c.get('modality')=='other' for c in classifications),
        'confirmed_small_molecule_candidates':sum(m.modality=='small_molecule' for m in b.molecules),
        'small_molecule_combination_candidates':len({e.molecule_id for e in latest if e.modality=='small_molecule' and e.extraction.get('candidate_classification',{}).get('is_combination')}
            & {m.molecule_id for m in b.molecules if m.modality=='small_molecule'}),
        'uncertain_candidates':sum(m.modality=='uncertain' for m in b.molecules),
        'raw_records_without_retained_lead':b.meta.counts['raw_records']-len(latest),
        'definition':'record counts refer to leading interventions in latest slice; confirmed = rule-based, not expert validated'}
    report['dedup'].update({'records_before':len(latest),'molecules_after':len(b.molecules),
        'automatic_matches_by_rule':dict(Counter(x.get('resolution_rule','missing') for x in lineage)),
        'manual_review_pairs':len(review_pairs),'review_pairs':review_pairs,
        'similarity_distribution':dict(Counter(str(round(x['similarity'],2)) for x in review_pairs)),
        'alias_conflicts':registry.conflicts,'human_reviewed_pairs':None,'precision':None,'recall':None,
        'validation_note':'Precision/recall не рассчитаны: нет независимой экспертной разметки; фактические точность и полнота неизвестны',
        'registry_version':'alias_registry_v2.json','legacy_registry_preserved':True})
    grouped_lineage={}
    for e in latest:
        grouped_lineage.setdefault(e.molecule_id,[]).append(e.extraction.get('lineage',{}))
    automatic_groups=[{'molecule_id':mid,'rule':'exact_primary_or_explicit_development_code',
        'confidence':'derived_identity_not_independently_validated','reason':'matching normalized name or registry-listed code',
        'records':records} for mid,records in grouped_lineage.items() if len(records)>1]
    report['dedup']['automatic_group_count']=len(automatic_groups)
    report['dedup']['automatic_match_counts']={k:v for k,v in report['dedup']['automatic_matches_by_rule'].items() if k not in {'new','alias_conflict'}}
    report['dedup']['unique_alias_conflicts']=len({tuple(c['candidate_ids']) for c in registry.conflicts})
    report['dedup']['records_linked_to_existing_candidate']=len(latest)-len(grouped_lineage)
    report['dedup']['record_preservation']='All study records retained as events; molecules_after counts candidate groups, not deletion of study records'
    _write_json(OUT / 'dedup_lineage.json',automatic_groups)
    _write_json(OUT / 'dedup_review.json',{'pairs':review_pairs,'conflicts':registry.conflicts,'reviewer':None,
        'note':'Read only: no authentication, no human decision simulated'})
    comparison = build_market_comparison(slice_b)
    report["market_comparison"] = {"path": "out/market_comparison.json", "status": comparison["status"],
                                   "rows": len(comparison["rows"]), "source_inventory_accessed_on": comparison["source_inventory_accessed_on"]}

    OUT.mkdir(parents=True, exist_ok=True)
    _write_json(OUT / "feed.json", [mol.to_dict() for mol in feed])
    _write_json(OUT / "dossiers.json", dossiers)
    _write_json(OUT / "diff.json", diff)
    _write_json(OUT / "run_report.json", report)
    _write_json(OUT / "slices.json", [bd.meta.to_dict() | {"coverage": bd.coverage} for bd in bundles.values()])
    _write_json(OUT / "market.json", market_by_mol)
    _write_json(OUT / "market_comparison.json", comparison)

    rows = []
    for mol in feed:
        row = {
            "molecule_id": mol.molecule_id,
            "name": mol.display_name,
            "area": mol.therapeutic_area,
            "modality": mol.modality,
            "max_phase": mol.max_phase,
            "score": mol.score,
            "n_events": mol.n_events,
            "last_event_date": mol.last_event_date,
            "delta": json.dumps(mol.delta, ensure_ascii=False),
            "data_gaps": "; ".join(mol.data_gaps),
        }
        rows.append(row)
    pd.DataFrame(rows).to_csv(OUT / "feed.csv", index=False)

    try:
        from .watchlist import refresh as refresh_watch

        refresh_watch()
    except Exception:  # noqa: BLE001 - подписки не должны ломать основной проход
        pass

    return {
        "feed": [m.to_dict() for m in feed],
        "dossiers": dossiers,
        "diff": diff,
        "report": report,
    }


PHARMA_MODALITIES = {
    "small_molecule",
}
NOVEL_MODALITIES = {"cell_therapy", "gene_therapy", "oligonucleotide"}
CANDIDATE_PHASES = {"1", "1/2", "2", "2/3"}


def load_established() -> set[str]:
    path = OUT.parent / "data" / "established_generics.txt"
    if not path.exists():
        return set()
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            names.add(normalize_name(line))
    return names


def has_development_code(mol: Molecule) -> bool:
    return any(is_code_like(normalize_name(a)) for a in mol.aliases)


def is_candidate(mol: Molecule, established: set[str]) -> bool:
    """Отбор в выпуск.

    Кандидат — это препарат, а не устройство или процедура; фаза I–II; не
    устоявшийся дженерик; и есть коммерческий сигнал: код разработки, индустрия
    или новая модальность. Одиночные академические исследования без кода
    разработки в выпуск не попадают, но остаются в срезе.
    """
    if mol.modality not in PHARMA_MODALITIES:
        return False
    if mol.max_phase not in CANDIDATE_PHASES:
        return False
    names = {normalize_name(mol.display_name)} | {normalize_name(a) for a in mol.aliases}
    if names & established:
        return False
    commercial = (
        has_development_code(mol)
        or "INDUSTRY" in mol.sponsor_classes
        or mol.modality in NOVEL_MODALITIES
    )
    return commercial


def select_feed(molecules: list[Molecule], size: int) -> list[Molecule]:
    """Сначала по одному кандидату на направление, затем добор по баллу.

    Так выпуск не схлопывается в одну онкологию, но и не теряет сильнейших.
    """
    established = load_established()
    eligible = [m for m in molecules if is_candidate(m, established)
                and m.score is not None
                and m.score_breakdown.get("status") == "rankable_provisional"
                and m.score_breakdown.get("gates", {}).get("passed")]
    ranked = sorted(
        eligible,
        key=lambda m: (
            -(m.score or 0),
            m.molecule_id,
        ),
    )
    seen_areas: set[str] = set()
    selected: list[Molecule] = []
    for mol in ranked:
        if mol.therapeutic_area in {"other", ""}:
            continue
        if mol.therapeutic_area not in seen_areas and len(selected) < size:
            selected.append(mol)
            seen_areas.add(mol.therapeutic_area)
    for mol in ranked:
        if len(selected) >= size:
            break
        if mol not in selected:
            selected.append(mol)
    return sorted(selected[:size], key=lambda m: -m.score)


def build_report(
    cfg: dict[str, Any],
    bundles: list[SliceBundle],
    registry: AliasRegistry,
    diff: dict[str, Any],
    feed: list[Molecule],
    elapsed: float,
    feed_limit: int,
) -> dict[str, Any]:
    all_events = [e for b in bundles for e in b.events]
    checks = {
        "event_ids_unique": all(
            len({e.event_id for e in b.events}) == len(b.events) for b in bundles
        ),
        "all_events_have_molecule": all(bool(e.molecule_id) for e in all_events),
        "all_events_have_event_date": all(bool(e.event_date) for e in all_events),
        "all_events_have_source_url": all(bool(e.source_url) for e in all_events),
        "dates_are_iso": all(
            _is_iso(e.event_date) and _is_iso(e.retrieved_at[:10]) for e in all_events
        ),
        "feed_within_limit": len(feed) <= feed_limit,
        "every_feed_item_scored": all(m.score is not None for m in feed),
    }
    missing_endpoints = sum(
        1
        for e in all_events
        if not e.extraction.get("endpoints")
        or e.extraction.get("endpoints") == ["unspecified"]
    )
    scored = [m for b in bundles for m in b.molecules]
    statuses = Counter((m.score_breakdown or {}).get("status", "missing") for m in scored)
    missing_components = Counter(
        name for m in scored
        for name, component in ((m.score_breakdown or {}).get("components") or {}).items()
        if component.get("value") is None
    )
    blocked_reasons = Counter(
        reason for m in scored
        for reason in ((m.score_breakdown or {}).get("gates") or {}).get("blockers", [])
    )
    return {
        "generated_at": utc_now(),
        "runtime_sec": round(elapsed, 1),
        "slices": [
            {
                "id": b.meta.slice_id,
                "label": b.meta.label,
                "cutoff": b.meta.cutoff,
                "counts": b.meta.counts,
                "built_at": b.meta.built_at,
                "sources": [s.to_dict() for s in b.meta.sources],
                "coverage": b.coverage,
            }
            for b in bundles
        ],
        "dedup": {
            "molecules_in_registry": len(registry.molecules),
            "merges": len(registry.merge_log),
            "last_merges": registry.merge_log[-5:],
        },
        "diff_summary": diff["summary"],
        "scoring": {
            "model_version": cfg["scoring"]["model_version"],
            "provisional": True,
            "externally_validated": False,
            "weights": cfg["scoring"]["weights"],
            "minimum_weight_coverage": cfg["scoring"]["minimum_weight_coverage"],
            "molecule_profiles": len(scored),
            "status_counts": dict(statuses),
            "missing_component_counts": dict(missing_components),
            "gate_blocker_counts": dict(blocked_reasons),
            "negative_results_and_safety_review": "not_assessed_from_registry_status_only",
        },
        "quality": {
            "checks": checks,
            "all_passed": all(checks.values()),
            "events_without_endpoints": missing_endpoints,
            "events_without_endpoints_share": round(missing_endpoints / max(1, len(all_events)), 3),
        },
        "limitations": [
            "Историческое состояние CT.gov восстановлено по LastUpdatePostDate: промежуточные версии записей недоступны.",
            "jRCT и CDE/ChiCTR не отдают машиночитаемые данные: покрытие Японии и Китая ограничено площадками в CT.gov и ручным экспортом.",
            "Значения по РФ и эпидемиология помечены как демонстрационные допущения и требуют замены выгрузкой ГРЛС и статистикой.",
            "Патентный статус не загружен: свобода операций не подтверждена.",
        ],
    }


def _load_json(rel: str) -> dict[str, Any]:
    from .config import ROOT

    path = ROOT / rel
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _slug(name: str) -> str:
    keep = [c if c.isalnum() else "-" for c in name.lower()]
    return "".join(keep).strip("-")[:60] or "molecule"


def _is_iso(value: str | None) -> bool:
    if not value:
        return False
    try:
        from datetime import date

        date.fromisoformat(value[:10])
        return True
    except ValueError:
        return False
