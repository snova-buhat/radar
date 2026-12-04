import pandas as pd
from typing import Dict, List, Optional
from .extract import extract_trial_params
from .normalize import load_alias_registry


def validate_clinical_comparability(
    molecule: Dict,
    target_cohort: Dict,
    trials_df: pd.DataFrame
) -> Dict:
    results = {
        "molecule": molecule.get("name"),
        "is_comparable": True,
        "mismatches": [],
        "missing_data": [],
        "comparable_trials": []
    }

    alias_registry = load_alias_registry()
    molecule_aliases = alias_registry.get(molecule.get("name"), [molecule.get("name")])

    molecule_trials = trials_df[
        trials_df['drug_name'].isin(molecule_aliases) |
        trials_df['drug_code'].isin(molecule_aliases)
    ]

    if molecule_trials.empty:
        results["is_comparable"] = False
        results["mismatches"].append("Нет клинических испытаний для этой молекулы")
        return results

    for idx, trial in molecule_trials.iterrows():
        params = extract_trial_params(trial.to_dict())

        if target_cohort.get("metastatic") and not params.get("metastatic"):
            results["mismatches"].append(
                f"Испытание {trial['nct_id']}: нет подтверждения метастазов"
            )

        target_biomarkers = set(target_cohort.get("biomarkers", []))
        trial_biomarkers = set(params.get("biomarkers", []))
        if target_biomarkers and not target_biomarkers.issubset(trial_biomarkers):
            results["mismatches"].append(
                f"Испытание {trial['nct_id']}: биомаркеры {trial_biomarkers} не совпадают с целевыми {target_biomarkers}"
            )

        if params.get("primary_endpoint") not in ["OS", "PFS", "ORR"]:
            results["mismatches"].append(
                f"Испытание {trial['nct_id']}: конечная точка {params.get('primary_endpoint')} не является стандартной"
            )

        if not any(trial['nct_id'] in m for m in results["mismatches"]):
            results["comparable_trials"].append({
                "nct_id": trial['nct_id'],
                "phase": trial.get('phase'),
                "enrollment": trial.get('enrollment'),
                "primary_endpoint": params.get("primary_endpoint")
            })

    required_fields = ['phase', 'enrollment', 'primary_endpoint', 'start_date']
    for field in required_fields:
        if molecule_trials[field].isna().any():
            results["missing_data"].append(f"Пропущены данные в поле: {field}")

    results["is_comparable"] = len(results["comparable_trials"]) > 0 and len(results["mismatches"]) == 0
    return results
