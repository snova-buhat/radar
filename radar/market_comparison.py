"""Reproducible, fail-closed country comparison from saved clinical events and evidence inventory."""
from __future__ import annotations
import csv, json
from collections import defaultdict
from pathlib import Path
from typing import Any
from .country_comparison import load_market_facts

ROOT = Path(__file__).resolve().parents[1]
COUNTRY_NAMES = {"US": {"US", "USA", "UNITED STATES"}, "JP": {"JP", "JAPAN"},
                 "CN": {"CN", "CHINA", "PEOPLE'S REPUBLIC OF CHINA"}, "RU": {"RU", "RUSSIA", "RUSSIAN FEDERATION"}}


def build_market_comparison(slice_id: str = "2026-11-29", root: Path = ROOT) -> dict[str, Any]:
    p = root / "data" / "clean" / slice_id / "events.csv"
    generated = None
    meta_path = root / "data" / "clean" / slice_id / "meta.json"
    if meta_path.exists():
        generated = json.loads(meta_path.read_text(encoding="utf-8")).get("built_at")
    rows = []
    country_trial_ids={c:set() for c in COUNTRY_NAMES}
    imported=load_market_facts(root/"data"/"manual"/"market_facts.csv")
    groups: dict[tuple[str,str], dict] = {}
    with p.open(encoding="utf-8", newline="") as f:
        for e in csv.DictReader(f):
            if e.get("modality") != "small_molecule":
                continue
            conditions = [x.strip() for x in e.get("conditions", "").split(";") if x.strip()]
            countries = {x.strip().upper() for x in e.get("countries", "").split(";") if x.strip()}
            for code,names in COUNTRY_NAMES.items():
                if countries & names: country_trial_ids[code].add(e.get("registry_id"))
            for condition in conditions or ["not_reported"]:
                key=(e.get("molecule_name", ""), condition)
                g=groups.setdefault(key, {"molecule_inn":e.get("molecule_name", ""), "indication":condition,
                                           "molecule_id":e.get("molecule_id"), "countries":defaultdict(set), "events":defaultdict(list)})
                g["events"][e.get("source", "")].append(e)
                for code, names in COUNTRY_NAMES.items():
                    if countries & names:
                        g["countries"][code].add(e.get("registry_id"))
    for g in groups.values():
        for country in ("US","JP","CN","RU"):
            sites = g["countries"].get(country, set())
            # Market and access metrics remain missing unless a country-specific fact is imported.
            rows.append({"molecule_id":g["molecule_id"], "molecule_inn":g["molecule_inn"],
                         "indication":g["indication"], "cohort":"not_available_from_registry",
                         "country":country, "period":slice_id,
                         "clinical_trial_site_count":len(sites) if sites else None,
                         "clinical_status":"observed_ctgov_site" if sites else "missing",
                         "national_trials":"missing", "registration":"missing", "eligible_population":"missing",
                         "reimbursement_access":"missing", "observed_price":"missing", "potential_starts":"missing",
                         "packs":"missing", "payer_budget":"missing", "manufacturer_revenue":"missing",
                         "source":"ClinicalTrials.gov" if sites else None,
                         "source_url":"https://clinicaltrials.gov/api/v2/studies" if sites else None,
                         "download_date":generated, "definition":"Distinct CT.gov registry IDs with at least one study location in country; international trials only",
                         "comparability":"site counts are not national registry coverage or market size"})
            row=rows[-1]
            row["supporting_facts"]=[fact for fact in imported["facts"] if fact["country"]==country and fact["indication"].casefold()==g["indication"].casefold() and fact["molecule_inn"].casefold()==g["molecule_inn"].casefold() and fact["cohort"]==row["cohort"] and fact["period"]==slice_id]
    ru_epi_path=root/"data"/"russian"/"epidemiology.json"
    epi_context=[]
    if ru_epi_path.exists():
        epi=json.loads(ru_epi_path.read_text(encoding="utf-8")); meta=epi.get("_meta",{})
        for area, block in epi.items():
            if area == "_meta" or not isinstance(block,dict): continue
            for metric, fact in block.items():
                if isinstance(fact,dict) and fact.get("value") is not None:
                    epi_context.append({"country":"RU","indication":area,"metric":metric,"value":fact["value"],
                        "unit":fact.get("unit"),"period":meta.get("as_of"),"definition":fact.get("denominator", metric),
                        "source":meta.get("source"),"source_url":meta.get("url"),"publication_date":None,
                        "download_date":generated,"status":"official","scope":"population_context_not_candidate_eligible_cohort",
                        "limitation":meta.get("warning")})
    inventory = json.loads((root/"data"/"source_inventory.json").read_text(encoding="utf-8")) if (root/"data"/"source_inventory.json").exists() else {"sources":[]}
    return {"schema_version":"1.0", "slice":slice_id, "generated_at":generated,
            "scope":"small_molecule × indication × registry cohort × country × period",
            "status":"partial_evidence_only", "rows":rows,
            "small_molecule_trial_ids_with_country_site":{c:len(ids) for c,ids in country_trial_ids.items()},
            "coverage_warning":"CT.gov site presence is separated from national registry records, marketing authorization, access, price, and sales.",
            "source_inventory_accessed_on": inventory.get("accessed_on"),
            "source_inventory": inventory.get("sources", []),
            "context_facts": epi_context,
            "manual_market_facts_status": imported["status"],
            "manual_market_facts_rejected": imported["rejected"],
            "manual_market_facts": imported["facts"]}


def save_market_comparison(slice_id: str = "2026-11-29", root: Path = ROOT) -> dict:
    report=build_market_comparison(slice_id, root)
    out=root/"out"/"market_comparison.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report
