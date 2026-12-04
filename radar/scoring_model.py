"""Provisional, explainable candidate profiles. Not calibrated or clinically validated."""
from __future__ import annotations
import math
from typing import Any

REQUIRED_DIMENSIONS = {"clinical_maturity", "evidence_quality", "medical_need", "differentiation",
                       "competition_window", "commercial_feasibility", "strategy_fit"}


def validate_scoring_config(cfg: dict) -> None:
    scoring=cfg.get("scoring") or {}; weights=scoring.get("weights") or {}
    if set(weights)!=REQUIRED_DIMENSIONS:
        raise ValueError("scoring weights must define exactly the seven model dimensions")
    if any(not math.isfinite(float(v)) or float(v)<0 for v in weights.values()) or sum(weights.values())<=0:
        raise ValueError("scoring weights must be finite nonnegative values with positive sum")
    if not 0 < float(scoring.get("minimum_weight_coverage",0)) <= 1:
        raise ValueError("minimum_weight_coverage must be in (0,1]")
    points=scoring.get("phase_points") or {}
    if not points or any(not math.isfinite(float(v)) or not 0 <= float(v) <= 1 for v in points.values()):
        raise ValueError("phase_points must contain finite values in [0,1]")


def weighted_profile(components: dict, weights: dict, minimum_coverage: float) -> dict:
    for key, component in components.items():
        value=component.get("value")
        if value is not None and (not math.isfinite(float(value)) or not 0 <= float(value) <= 1):
            raise ValueError(f"component {key} must be missing or in [0,1]")
        if key in weights and (not math.isfinite(float(weights[key])) or float(weights[key]) < 0):
            raise ValueError(f"weight {key} must be finite and nonnegative")
    available={k:v for k,v in components.items() if v.get("value") is not None
               and v.get('source_status') not in {'assumption','demo','illustrative','missing','synthetic_test_data','unverified'}}
    weight_sum=sum(float(weights[k]) for k in available)
    coverage=weight_sum/sum(float(v) for v in weights.values()) if sum(weights.values()) else 0
    score=(100*sum(float(weights[k])*float(v["value"]) for k,v in available.items())/weight_sum) if weight_sum else None
    rank_status="rankable_provisional" if score is not None and coverage>=minimum_coverage else "insufficient_data"
    return {"score":round(score,1) if rank_status=='rankable_provisional' else None,"weight_coverage":round(coverage,3),
            "status":rank_status,"weights_used":{k:weights[k] for k in available},
            "contributions":{k:round(float(weights[k])*float(v["value"])/weight_sum*100,2) for k,v in available.items()} if weight_sum else {}}


def build_gates(molecule, events: list, negative_ratio_limit: float=.5) -> dict:
    latest=max(events,key=lambda e:e.event_date or "",default=None)
    has_identity=bool(molecule.molecule_id and molecule.display_name and molecule.modality not in {'uncertain','other'})
    fields=(latest.extraction.get("fields_present",{}) if latest else {})
    has_clinical_context=bool(molecule.conditions and molecule.max_phase not in {"n/a",""} and latest
                              and fields.get("eligibility") and molecule.modality not in {"other",""})
    from urllib.parse import urlparse
    hosts={'clinicaltrials_gov':{'clinicaltrials.gov'},'jrct':{'jrct.mhlw.go.jp','jrct.niph.go.jp'},
           'cde_chictr':{'www.chictr.org.cn','chictr.org.cn','www.chinadrugtrials.org.cn','chinadrugtrials.org.cn'}}
    trusted_sources=bool(events) and all(
        bool(e.registry_id) and urlparse(e.source_url or '').scheme=='https'
        and urlparse(e.source_url or '').hostname in hosts.get(e.source,set())
        and e.provenance not in {'assumption','demo','illustrative','unavailable'} for e in events)
    negative=sum(molecule.statuses.get(x,0) for x in ("TERMINATED","WITHDRAWN","SUSPENDED"))
    ratio=negative/max(1,molecule.n_events)
    checks={"identified_molecule":has_identity,"clinical_context_present":has_clinical_context,
            "source_traceable":trusted_sources,"negative_signal_not_dominant":ratio<negative_ratio_limit}
    checks['clinical_status_known']=bool(events) and all(e.status and e.status not in {'UNKNOWN','n/a'} for e in events)
    checks['no_phase_regression']=not bool(molecule.delta.get('phase_down'))
    checks['no_unreviewed_negative_signal']=not any(
        (e.extraction or {}).get('negative_results') or (e.extraction or {}).get('safety_signal')
        for e in events)
    blockers=[k for k,v in checks.items() if not v]
    return {"checks":checks,"passed":not blockers,"blockers":blockers,"negative_trial_ratio":round(ratio,3),
            "negative_results_review":"not_assessed_from_registry_status_only",
            "warnings":["Registry status is not a substitute for review of published negative results and safety findings"]}


def strategy_scenarios(modality: str, explicit_strategy: str|None=None) -> dict:
    # No cross-strategy manufacturing heuristic: each scenario has a distinct input contract.
    required={
        "own_development":["territorial rights and freedom to operate","clinical plan and development costs/timeline",
                           "company clinical/regulatory capabilities","CMC and dosage-form plan"],
        "licensing":["asset owner and licensable territory","rights and exclusivity terms","clinical data package and diligence findings",
                     "upfront/milestones/royalties and expected timeline"],
        "manufacturing":["registration/marketing authorization in territory","patent and freedom-to-operate review",
                         "API/formulation/technology-transfer package","GMP site capacity, costs, quality and supply terms"],
    }
    if explicit_strategy and explicit_strategy not in required: raise ValueError("unknown strategy")
    selected=[explicit_strategy] if explicit_strategy else list(required)
    return {key:{"score":None,"status":"insufficient_data",
                 "rationale":f"Оценка сценария «{key}» невозможна без данных по условиям именно этой стратегии",
                 "required_inputs":required[key]}
            for key in selected}
