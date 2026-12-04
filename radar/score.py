"""Прозрачный скоринг перспективности.

Каждая компонента возвращает значение 0..1, обоснование и ссылки на события.
Если данных нет, компонента не подменяется догадкой: она исключается из расчёта,
веса перенормируются, а пробел попадает в data_gaps.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from .models import Event, Molecule
from .scoring_model import validate_scoring_config, weighted_profile, build_gates, strategy_scenarios

MODALITY_MANUFACTURABILITY = {
    "small_molecule": (0.9, "Химический синтез, зрелая производственная база"),
    "biologic": (0.65, "Требуется биофарма-площадка и аналитическое сопровождение"),
    "vaccine": (0.7, "Нужна вакцинная платформа и холодовая цепь"),
    "oligonucleotide": (0.5, "Синтез олигонуклеотидов, узкая экспертиза"),
    "cell_therapy": (0.35, "Клеточный продукт: GMP-лаборатория, логистика, дозирование"),
    "gene_therapy": (0.3, "Векторное производство, специальные требования к площадке"),
    "device": (0.5, "Регуляторный путь как изделие, не как препарат"),
    "other": (0.4, "Модальность не определена — требуется уточнение"),
}

STRONG_ENDPOINTS = {"overall_survival", "progression_free", "hba1c", "lvef", "fev1", "viral_load"}


def score_molecules(
    molecules: list[Molecule],
    events: list[Event],
    cfg: dict[str, Any],
    ru_access: dict[str, Any],
) -> list[Molecule]:
    validate_scoring_config(cfg)
    weights = cfg["scoring"]["weights"]
    legacy_weights = {"clinical_maturity": .25, "evidence_quality": .15, "differentiation": .15,
                      "competition_gap": .15, "ru_access_gap": .20, "manufacturability": .10}
    phase_points = cfg["scoring"]["phase_points"]
    by_area_phase = Counter((m.therapeutic_area, m.max_phase) for m in molecules if m.modality=='small_molecule')
    max_area_phase = max(by_area_phase.values()) if by_area_phase else 1
    events_by_mol: dict[str, list[Event]] = {}
    for e in events:
        events_by_mol.setdefault(e.molecule_id, []).append(e)

    by_condition: dict[str, set[str]] = {}
    for e in events:
        for condition in e.conditions:
            key = condition.strip().lower()
            if key:
                by_condition.setdefault(key, set()).add(e.molecule_id)

    for mol in molecules:
        mol_events = events_by_mol.get(mol.molecule_id, [])
        latest = max(mol_events, key=lambda e: e.event_date or "", default=None)
        extraction = (latest.extraction if latest else {}) or {}
        gaps: list[str] = []

        maturity_val = _clinical_maturity(mol, phase_points)
        maturity = {
            "value": maturity_val,
            "rationale": f"Максимальная фаза {mol.max_phase}, исследований: {mol.n_events}",
            "evidence": mol.events[:5],
        }

        evidence_val, evidence_note = _evidence_quality(extraction, gaps)
        evidence = {"value": evidence_val, "rationale": evidence_note, "evidence": [latest.registry_id] if latest else []}

        diff_val, diff_note = _differentiation(
            mol, extraction, by_area_phase, max_area_phase, gaps
        )
        differentiation = {"value": diff_val, "rationale": diff_note, "evidence": []}

        competition_val, competition_note = _competition_gap(mol, by_condition)
        has_condition_match = any(c.strip().lower() in by_condition for c in mol.conditions if c.strip())
        if not has_condition_match:
            gaps.append("нет сопоставимой нозологии для оценки конкурентной динамики")
        competition = {"value": competition_val if has_condition_match else None,
                       "rationale": competition_note, "evidence": []}

        ru_val, ru_note = _ru_access_gap(mol, ru_access)
        ru = {"value": ru_val, "rationale": ru_note, "evidence": []}
        if ru_val is None:
            gaps.append("нет данных о зарегистрированных альтернативах в РФ")

        man_val, man_note = MODALITY_MANUFACTURABILITY.get(mol.modality, MODALITY_MANUFACTURABILITY["other"])
        manufacturability = {"value": man_val, "rationale": man_note, "evidence": []}

        legacy_components = {
            "clinical_maturity": maturity,
            "evidence_quality": evidence,
            "differentiation": differentiation,
            "competition_gap": competition,
            "ru_access_gap": ru,
            "manufacturability": manufacturability,
        }

        comp = {
            "clinical_maturity": {**maturity,"source_status":"derived","confidence":"low","limitations":["phase and event count are registry-derived proxies"]},
            "evidence_quality": {"value":evidence_val,"rationale":evidence_note,"evidence":[latest.registry_id] if latest else [],
                                 "source_status":"derived","confidence":"low","limitations":["rule-based extraction, not expert review"]},
            "medical_need": {"value":None,"rationale":"Число регистраций в направлении не доказывает неудовлетворённую потребность целевой когорты. "+ru_note,"evidence":[],"source_status":"missing","confidence":"low"},
            "differentiation": {"value":diff_val,"rationale":diff_note,"evidence":[],"source_status":"derived","confidence":"low",
                                "limitations":["biomarker/modality/title heuristics are not comparative clinical evidence"]},
            "competition_window": {"value":competition_val if has_condition_match else None,"rationale":competition_note,"evidence":[],
                                   "source_status":"derived" if has_condition_match else "missing","confidence":"low",
                                   "limitations":["condition-level registry counts are not approved treatment alternatives or launch-date forecasts"]},
            "commercial_feasibility": {"value":None,"rationale":"Нет проверенных данных о цене, возмещении, популяции и чистой выручке",
                                       "evidence":[],"source_status":"missing","confidence":"none"},
            "strategy_fit": {"value":None,"rationale":"Не задана стратегия и возможности компании","evidence":[],"source_status":"missing","confidence":"none"},
        }
        gaps.extend([
            "нет сопоставимых данных о популяции, доступе, цене и чистой выручке для коммерческого профиля",
            "не заданы стратегия и возможности компании для оценки стратегического соответствия",
            "отрицательные публикации и сигналы безопасности не проверены автоматически",
        ])
        gates=build_gates(mol,mol_events)
        for component in comp.values():
            component['sources']=[{'registry_id':e.registry_id,'source_url':e.source_url,
                'date':e.event_date,'retrieved_at':e.retrieved_at,'conditions':e.conditions,
                'status':e.status,'phase':e.phase} for e in mol_events]
        profile=weighted_profile(comp,weights,float(cfg["scoring"]["minimum_weight_coverage"]))
        if not gates["passed"]:
            profile["status"]="blocked_by_gate"
            profile['score']=None
        legacy_used={k:v for k,v in legacy_components.items() if v["value"] is not None}
        legacy_total=sum(legacy_weights[k] for k in legacy_used)
        legacy_raw=sum(legacy_weights[k]*v["value"] for k,v in legacy_used.items())/legacy_total if legacy_total else None
        penalty, penalty_note = _risk_penalty(mol)
        boost, boost_note = _delta_boost(mol)
        legacy_score=round(min(100.0,100*legacy_raw*penalty+boost),1) if legacy_raw is not None else None

        if not extraction.get("fields_present", {}).get("endpoints"):
            gaps.append("не извлечены конечные точки")
        if not mol.n_trials_by_country:
            gaps.append("не указаны страны проведения")
        if mol.max_phase in {"e1", "1"}:
            gaps.append("ранняя фаза: клиническая неопределённость высокая")

        mol.score = profile["score"] if profile["status"] == "rankable_provisional" else None
        mol.score_breakdown = {
            "model_version":cfg["scoring"]["model_version"],"status":profile["status"],"provisional":True,
            "clinical_profile":profile,"commercial_profile":{"score":None,"status":"insufficient_data"},
            "strategy_profile":{"score":None,"status":"insufficient_data"},
            "components":comp,"weights":weights,"legacy_components":legacy_components,"weights_applied":profile["weights_used"],
            "contributions":profile["contributions"],"gates":gates,"completeness":profile["weight_coverage"],
            "strategy_scenarios":strategy_scenarios(mol.modality),
            "legacy_score_diagnostic_only":legacy_score,
            "legacy_penalty": {"factor": penalty, "reason": penalty_note},
            "legacy_delta_boost": {"points": boost, "reason": boost_note},
            "formula": "weighted mean over available provisional clinical dimensions, only after gates and minimum weight coverage",
        }
        mol.data_gaps = sorted(set(gaps))

    analyze_rank_sensitivity(molecules,cfg)
    return molecules


def analyze_rank_sensitivity(molecules: list[Molecule], cfg: dict[str, Any]) -> dict[str, Any]:
    weights=cfg["scoring"]["weights"]; ranked=[m for m in molecules if m.score is not None and m.score_breakdown.get("gates",{}).get("passed")]
    base=sorted(ranked,key=lambda m:(-m.score,m.molecule_id)); k=int(cfg["scoring"].get("top_k_sensitivity",5))
    base_top={m.molecule_id for m in base[:k]}; counts={mid:0 for mid in base_top}; rank_positions={m.molecule_id:[i+1] for i,m in enumerate(base)}; scenarios=0
    for dim in weights:
        for factor in (.75,1.25):
            perturbed={d:w*(factor if d==dim else 1) for d,w in weights.items()}
            rows=[]
            for m in ranked:
                c=m.score_breakdown["components"]; available=[d for d in perturbed if c[d]["value"] is not None]
                denom=sum(perturbed[d] for d in available)
                val=100*sum(perturbed[d]*c[d]["value"] for d in available)/denom if denom else -1
                rows.append((val,m.molecule_id))
            ordered=sorted(rows,key=lambda x:(-x[0],x[1]))
            top={mid for _,mid in ordered[:k]}
            for i,(_,mid) in enumerate(ordered):
                rank_positions.setdefault(mid,[]).append(i+1)
            for mid in base_top: counts[mid]+=mid in top
            scenarios+=1
    for m in molecules:
        if m.molecule_id in counts:
            comps=m.score_breakdown["components"]
            def top_ids(excluded):
                vals=[]
                for candidate in ranked:
                    cc=candidate.score_breakdown["components"]
                    avail=[d for d in weights if d not in excluded and cc[d]["value"] is not None]
                    den=sum(weights[d] for d in avail)
                    val=sum(weights[d]*cc[d]["value"] for d in avail)/den if den else -1
                    vals.append((val,candidate.molecule_id))
                return {mid for _,mid in sorted(vals,key=lambda x:(-x[0],x[1]))[:k]}
            without_commercial=top_ids({"commercial_feasibility","strategy_fit"})
            without_need=top_ids({"medical_need"})
            m.score_breakdown["sensitivity"]={"top_k":k,"weight_perturbation":"±25% one weight at a time, renormalized",
                "top_k_retention":round(counts[m.molecule_id]/scenarios,3),"scenarios":scenarios,
                "base_rank":rank_positions[m.molecule_id][0],"rank_range":{"min":min(rank_positions[m.molecule_id]),"max":max(rank_positions[m.molecule_id])},
                "without_commercial_components":{"top_k_retention":round(m.molecule_id in without_commercial,3),"top_k":k},
                "without_medical_need_or_RU_proxy":{"top_k_retention":round(m.molecule_id in without_need,3),"top_k":k}}
        else:
            m.score_breakdown["sensitivity"]={"top_k":k,"top_k_retention":None,"status":"not_in_base_top_k_or_not_rankable"}
    return {"top_k":k,"scenarios":scenarios,"base_top":sorted(base_top)}


def _clinical_maturity(mol: Molecule, phase_points: dict[str, float]) -> float:
    base = phase_points.get(mol.max_phase, 0.2)
    bonus = min(0.15, 0.04 * max(0, mol.n_events - 1))
    return round(min(1.0, base + bonus), 3)


def _evidence_quality(extraction: dict[str, Any], gaps: list[str]) -> tuple[float | None, str]:
    flags = extraction.get("design_flags") or {}
    endpoints = set(extraction.get("endpoints") or [])
    if not extraction:
        gaps.append("нет извлечённых параметров исследования")
        return None, "Параметры не извлечены"

    value = 0.15
    notes = []
    if flags.get("randomized"):
        value += 0.35
        notes.append("рандомизация")
    if flags.get("blinded"):
        value += 0.2
        notes.append("ослепление")
    if flags.get("active_comparator"):
        value += 0.15
        notes.append("активный компаратор")
    if endpoints & STRONG_ENDPOINTS:
        value += 0.15
        notes.append("клинически значимая конечная точка")
    if not notes:
        notes.append("дизайн без подтверждённых признаков качества")
    return round(min(1.0, value), 3), ", ".join(notes)


def _differentiation(
    mol: Molecule,
    extraction: dict[str, Any],
    by_area_phase: Counter,
    max_area_phase: int,
    gaps: list[str],
) -> tuple[float | None, str]:
    crowding = by_area_phase[(mol.therapeutic_area, mol.max_phase)]
    uncrowded = 1.0 - (crowding / max_area_phase)
    biomarkers = extraction.get("biomarkers") or []
    biomarker_score = min(1.0, 0.25 + 0.25 * len(biomarkers))
    novelty_modality = 0.8 if mol.modality in {"cell_therapy", "gene_therapy", "oligonucleotide"} else 0.45
    title_blob = " ".join([latest_title(extraction)])
    first_in_class = 1.0 if any(
        k in title_blob for k in ("first-in-class", "first in class", "next-generation", "novel")
    ) else 0.3
    value = round(
        0.35 * biomarker_score + 0.25 * novelty_modality + 0.2 * uncrowded + 0.2 * first_in_class, 3
    )
    return value, (
        f"Плотность на фазе {mol.max_phase} в направлении: {crowding}; "
        f"биомаркеры: {', '.join(biomarkers) if biomarkers else 'не указаны'}; "
        f"модальность: {mol.modality}"
    )


def _competition_gap(mol: Molecule, by_condition: dict[str, set[str]]) -> tuple[float, str]:
    counts = [len(by_condition[c.strip().lower()]) for c in mol.conditions if c.strip().lower() in by_condition]
    if not counts:
        return 0.5, "Нет сопоставимого регистрационного контекста по нозологии"
    competitors = max(counts)
    value = round(1.0 / (1.0 + math.log1p(max(0, competitors - 1))), 3)
    return value, f"Молекул на той же нозологии: {competitors}"


def _ru_access_gap(mol: Molecule, ru_access: dict[str, Any]) -> tuple[float | None, str]:
    meta = ru_access.get("_meta", {})
    if meta.get("kind") in {"illustrative", "demo", "assumption", "synthetic_test_data"}:
        return None, f"Демонстрационные данные исключены из скоринга (статус: {meta.get('kind')})"
    entry = (ru_access.get("areas") or {}).get(mol.therapeutic_area)
    if not entry:
        return None, "Нет данных по РФ"
    options = entry.get("registered_options")
    if options is None:
        return None, "Нет данных по РФ"
    if options <= 1:
        value = 1.0
    elif options <= 3:
        value = 0.7
    else:
        value = 0.35
    return value, (
        f"Зарегистрированных альтернатив: {options} ({entry.get('note', '')}); "
        f"источник: {ru_access.get('_meta', {}).get('source', 'не указан')}, "
        f"статус: {ru_access.get('_meta', {}).get('kind', 'не указан')}"
    )


def _risk_penalty(mol: Molecule) -> tuple[float, str]:
    negative = sum(mol.statuses.get(s, 0) for s in ("TERMINATED", "WITHDRAWN", "SUSPENDED"))
    if not negative:
        return 1.0, ""
    share = negative / max(1, mol.n_events)
    return round(max(0.5, 1.0 - 0.5 * share), 3), f"доля остановленных/отозванных: {share:.0%}"


def _delta_boost(mol: Molecule) -> tuple[float, str]:
    boost = 0.0
    notes = []
    if mol.delta.get("phase_up"):
        boost += 5
        notes.append("рост фазы")
    new_trials = mol.delta.get("new_trials") or 0
    if new_trials:
        boost += min(6, 2 * new_trials)
        notes.append(f"новых исследований: {new_trials}")
    if mol.delta.get("kind") == "new_molecule":
        boost += 2
        notes.append("новая молекула в срезе")
    return boost, ", ".join(notes) or "изменений нет"


def latest_title(extraction: dict[str, Any]) -> str:
    return str(extraction.get("title", ""))

