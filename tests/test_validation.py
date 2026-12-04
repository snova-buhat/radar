import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.validation import (  # noqa: E402
    TargetCohort,
    parse_population,
    select_competitors,
    validate_molecule,
    validate_trial,
    validate_trial_rows,
)


def event(rid, biomarkers=None, lines=None, endpoints=None, condition="metastatic castration-resistant prostate cancer", phase="2", n=100):
    return {
        "registry_id": rid,
        "title": f"Study {rid}",
        "conditions": [condition],
        "phase": phase,
        "enrollment": n,
        "extraction": {
            "biomarkers": biomarkers or [],
            "line_of_therapy": lines or [],
            "endpoints": endpoints or [],
        },
    }


COHORT = TargetCohort(
    label="BRCA/HRR mCRPC после ARPI",
    area="oncology",
    line="post_arpi",
    biomarkers=("BRCA1", "BRCA2"),
    metastatic=True,
)


class ValidationTests(unittest.TestCase):
    def test_comparable_trial(self):
        verdict = validate_trial(event("N1", ["BRCA2"], ["post_arpi"], ["progression_free"]), COHORT)
        self.assertEqual(verdict.verdict, "comparable", verdict.reasons + verdict.warnings)

    def test_biomarker_and_line_mismatch(self):
        verdict = validate_trial(event("N2", ["AR-V7"], ["first_line"], ["progression_free"]), COHORT)
        self.assertEqual(verdict.verdict, "not_comparable")
        joined = " ".join(verdict.reasons)
        self.assertIn("BIOMARKER_MISMATCH", joined)
        self.assertIn("LINE_MISMATCH", joined)

    def test_missing_data_is_partial_not_failure(self):
        verdict = validate_trial(event("N3", [], [], ["unspecified"]), COHORT)
        self.assertEqual(verdict.verdict, "partial")
        self.assertIn("BIOMARKER_NOT_REPORTED", verdict.warnings)
        self.assertIn("LINE_NOT_REPORTED", verdict.warnings)
        self.assertIn("ENDPOINT_NOT_STANDARD", verdict.warnings)

    def test_non_metastatic_is_hard_mismatch(self):
        verdict = validate_trial(
            event("N4", ["BRCA1"], ["post_arpi"], ["overall_survival"], condition="localized prostate cancer"),
            COHORT,
        )
        self.assertIn("NOT_METASTATIC", verdict.reasons)

    def test_molecule_verdict_is_partial_when_mixed(self):
        events = [
            event("N1", ["BRCA2"], ["post_arpi"], ["progression_free"]),
            event("N2", ["AR-V7"], ["first_line"], ["progression_free"]),
        ]
        result = validate_molecule({"molecule_id": "m1", "display_name": "Olaparib"}, events, COHORT)
        self.assertEqual(result["verdict"], "partial")
        self.assertFalse(result["is_comparable"])
        self.assertEqual(result["counts"]["comparable"], 1)

    def test_no_trials_is_insufficient_data(self):
        result = validate_molecule({"molecule_id": "m2", "display_name": "X"}, [], COHORT)
        self.assertEqual(result["verdict"], "insufficient_data")

    def test_competitor_requires_same_area_and_overlap(self):
        molecules = [
            {"molecule_id": "m1", "display_name": "Olaparib", "therapeutic_area": "oncology", "max_phase": "2", "conditions": ["prostate cancer"]},
            {"molecule_id": "m2", "display_name": "Niraparib", "therapeutic_area": "oncology", "max_phase": "2", "conditions": ["prostate cancer"]},
            {"molecule_id": "m3", "display_name": "Statins", "therapeutic_area": "cardiology", "max_phase": "2", "conditions": ["prostate cancer"]},
        ]
        by_mol = {
            "m1": [event("N1", ["BRCA2"], ["post_arpi"], ["progression_free"])],
            "m2": [event("N2", ["BRCA1"], ["post_arpi"], ["progression_free"])],
            "m3": [event("N3", ["BRCA1"], ["post_arpi"], ["progression_free"])],
        }
        out = select_competitors(molecules[0], molecules, by_mol, COHORT)
        self.assertEqual([c["name"] for c in out], ["Niraparib"])
        self.assertTrue(out[0]["same_line"])

    def test_parse_population_text(self):
        features = parse_population("BRCA1/2 или ATM, прогрессия на ARPI, mCRPC")
        self.assertEqual(features["biomarkers"], ["ATM", "BRCA1", "BRCA2"])
        self.assertEqual(features["line"], "post_arpi")
        self.assertTrue(features["metastatic"])

    def test_registry_row_validation(self):
        rows = [
            {"id": "KI-16", "name": "PROfound cohort A", "population": "BRCA1/2 или ATM, прогрессия на ARPI, mCRPC", "phase": "3", "n": 245},
            {"id": "KI-17", "name": "PROpel", "population": "1-я линия mCRPC без отбора", "phase": "3", "n": 796},
        ]
        out = validate_trial_rows(rows, COHORT)
        self.assertEqual(out[0]["verdict"], "comparable")
        self.assertEqual(out[1]["verdict"], "not_comparable")


if __name__ == "__main__":
    unittest.main()
