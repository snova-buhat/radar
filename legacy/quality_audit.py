import json
from pathlib import Path
from typing import Dict, List
import pandas as pd
from .normalize import load_alias_registry, load_dedup_log
from .clinical_validation import validate_clinical_comparability

OUT_DIR = Path(__file__).parent.parent / "out"


def run_quality_audit(
    molecules_df: pd.DataFrame,
    trials_df: pd.DataFrame,
    target_cohort: Dict,
    slice_date: str
) -> Dict:
    audit = {
        "slice_date": slice_date,
        "molecules_total": len(molecules_df),
        "trials_total": len(trials_df),
        "duplicates": {
            "count": 0,
            "details": []
        },
        "missing_data": {
            "molecules": [],
            "trials": []
        },
        "comparability_issues": [],
        "cohort_overlaps": [],
        "source_coverage": {}
    }

    dedup_log = load_dedup_log()
    audit["duplicates"]["count"] = len(dedup_log.get("merges", []))
    audit["duplicates"]["details"] = dedup_log.get("merges", [])[:5]

    required_molecule_fields = ['name', 'phase', 'modality', 'direction']
    for idx, row in molecules_df.iterrows():
        missing = [f for f in required_molecule_fields if pd.isna(row.get(f))]
        if missing:
            audit["missing_data"]["molecules"].append({
                "molecule": row.get("name"),
                "missing_fields": missing
            })

    required_trial_fields = ['nct_id', 'phase', 'enrollment', 'primary_endpoint', 'start_date']
    for idx, row in trials_df.iterrows():
        missing = [f for f in required_trial_fields if pd.isna(row.get(f))]
        if missing:
            audit["missing_data"]["trials"].append({
                "nct_id": row.get("nct_id"),
                "missing_fields": missing
            })

    for idx, molecule in molecules_df.iterrows():
        validation = validate_clinical_comparability(
            molecule.to_dict(),
            target_cohort,
            trials_df
        )
        if not validation["is_comparable"]:
            audit["comparability_issues"].append({
                "molecule": molecule.get("name"),
                "mismatches": validation["mismatches"],
                "missing_data": validation["missing_data"]
            })

    cohort_signatures = {}
    for idx, trial in trials_df.iterrows():
        sig = f"{trial.get('phase')}_{trial.get('line_of_therapy')}_{trial.get('biomarkers')}"
        if sig in cohort_signatures:
            audit["cohort_overlaps"].append({
                "signature": sig,
                "trials": [cohort_signatures[sig], trial.get('nct_id')]
            })
        else:
            cohort_signatures[sig] = trial.get('nct_id')

    run_report_path = OUT_DIR / "run_report.json"
    if run_report_path.exists():
        run_report = json.loads(run_report_path.read_text())
        audit["source_coverage"] = run_report.get("source_status", {})

    return audit


def save_audit_to_report(audit: Dict):
    run_report_path = OUT_DIR / "run_report.json"

    if run_report_path.exists():
        run_report = json.loads(run_report_path.read_text())
    else:
        run_report = {}

    run_report["quality_audit"] = audit
    run_report["quality_audit"]["last_updated"] = "2026-11-29"

    run_report_path.write_text(json.dumps(run_report, ensure_ascii=False, indent=2))
    print(f"Аудит качества добавлен в {run_report_path}")
