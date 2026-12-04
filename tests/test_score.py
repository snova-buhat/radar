import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from factories import make_event, make_molecule  # noqa: E402

from radar.score import score_molecules  # noqa: E402

CFG = {
    "scoring": {
        "model_version": "synthetic_test_data",
        "weights": {
            "clinical_maturity": 0.25,
            "evidence_quality": 0.25,
            "medical_need": 0.15,
            "differentiation": 0.15,
            "competition_window": 0.1,
            "commercial_feasibility": 0.05,
            "strategy_fit": 0.05,
        },
        "minimum_weight_coverage": 0.6,
        "top_k_sensitivity": 3,
        "phase_points": {"e1": 0.25, "1": 0.35, "1/2": 0.55, "2": 0.7, "2/3": 0.85, "3": 0.95, "4": 1.0, "n/a": 0.2},
    }
}

RU = {
    "_meta": {"kind": "illustrative", "source": "тест"},
    "areas": {"oncology": {"registered_options": 4, "note": "есть альтернативы"}},
}


class ScoreTests(unittest.TestCase):
    def test_score_in_range_and_has_breakdown(self):
        mol = make_molecule()
        score_molecules([mol], [make_event()], CFG, RU)
        self.assertGreater(mol.score, 0)
        self.assertLessEqual(mol.score, 100)
        comps = mol.score_breakdown["components"]
        self.assertEqual(set(comps), set(CFG["scoring"]["weights"]))
        self.assertIsNone(comps["medical_need"]["value"])
        self.assertNotIn("ru_access_gap", mol.score_breakdown["weights_applied"])

    def test_missing_ru_data_is_a_gap_not_a_guess(self):
        mol = make_molecule(therapeutic_area="hematology")
        score_molecules([mol], [make_event(therapeutic_area="hematology")], CFG, RU)
        self.assertIsNone(mol.score_breakdown["components"]["medical_need"]["value"])
        self.assertIn("нет данных о зарегистрированных альтернативах в РФ", mol.data_gaps)

    def test_penalty_for_terminated_trials(self):
        good = make_molecule()
        bad = make_molecule(molecule_id="mol_bad", statuses={"TERMINATED": 1}, n_events=2)
        score_molecules([good, bad], [make_event(), make_event(molecule_id="mol_bad", status="TERMINATED")], CFG, RU)
        self.assertLess(good.score, 100)
        self.assertFalse(bad.score_breakdown["gates"]["checks"]["negative_signal_not_dominant"])

    def test_lower_phase_scores_lower(self):
        early = make_molecule(molecule_id="mol_e", max_phase="1")
        late = make_molecule(molecule_id="mol_l", max_phase="2/3")
        score_molecules([early, late], [make_event(molecule_id="mol_e", phase="1"), make_event(molecule_id="mol_l", phase="2/3")], CFG, RU)
        self.assertLess(early.score, late.score)


if __name__ == "__main__":
    unittest.main()
