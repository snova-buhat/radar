import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.economics import (  # noqa: E402
    PROFILES,
    ProfileError,
    _screening_profile,
    assess,
    economic_score,
    quadrant,
)


def profile(**over):
    data = {
        "molecule_id": "mol_test",
        "name": "Testmol",
        "condition": "test",
        "cohort": {
            "cohort_total": 1000,
            "test_coverage": 1.0,
            "mutation_rate": 1.0,
            "clinical_eligibility": 1.0,
            "therapy_access": 1.0,
            "market_share": 1.0,
            "stock_cohort_total": 0.0,
        },
        "candidate": {
            "name": "cand",
            "dose_per_cycle_mg": 100,
            "pack_strength_mg": 100,
            "cycle_length_days": 28,
            "contract_price_rub": 10000,
            "curve_median_months": 10,
            "curve_cycles": 12,
        },
        "comparator": {
            "name": "comp",
            "dose_per_cycle_mg": 100,
            "pack_strength_mg": 100,
            "cycle_length_days": 28,
            "contract_price_rub": 5000,
            "curve_median_months": 6,
            "curve_cycles": 12,
        },
        "effect": {"candidate": 1.0, "comparator": 0.5, "unit": "LY", "horizon_years": 1.0},
        "gdp_per_capita_rub": 1350000,
        "wtp_per_unit_rub": 4050000,
        "forecast_years": 3,
        "launch_year": 2028,
        "current_year": 2026,
        "phase_rank": 3,
    }
    data.update(over)
    return data


class EconomicAxisTests(unittest.TestCase):
    def test_assess_returns_economics_and_cea(self):
        result = assess(profile())
        self.assertEqual(result["status"], "assessed")
        self.assertGreater(result["economics"]["peak_revenue_rub"], 0)
        self.assertIn("icer_rub", result["cea"])
        self.assertEqual(result["inputs"]["effect_unit"], "LY")

    def test_score_range_and_components(self):
        result = assess(profile())
        scored = economic_score(result)
        self.assertEqual(scored["status"], "scored")
        self.assertGreaterEqual(scored["score"], 0)
        self.assertLessEqual(scored["score"], 100)
        self.assertIn("wtp_headroom", scored["components"])

    def test_score_is_independent_of_science(self):
        result = assess(profile())
        base = economic_score(result)["score"]
        result["science"] = {"score": 99, "phase": "3"}
        result["clinical_score"] = 99
        self.assertEqual(economic_score(result)["score"], base)

    def test_quadrants(self):
        self.assertEqual(quadrant(80, 80), "priority")
        self.assertEqual(quadrant(80, 40), "science_only")
        self.assertEqual(quadrant(40, 80), "economics_only")
        self.assertEqual(quadrant(40, 40), "low_both")
        self.assertEqual(quadrant(80, None), "econ_not_assessed")
        self.assertEqual(quadrant(None, 80), "science_not_assessed")

    def test_missing_required_field_is_explicit_error(self):
        bad = profile()
        bad["candidate"].pop("contract_price_rub")
        with self.assertRaises(ProfileError):
            assess(bad)

    def test_too_few_components_is_insufficient_not_zero(self):
        result = assess(profile())
        # Убираем все источники компонент, кроме рыночного потенциала.
        result["cea"]["icer_rub"] = None
        result["cea"]["max_price_at_wtp_rub"] = None
        result["current_price_rub"] = None
        result["rnpv_rub"] = None
        result["patent_clear_year"] = None
        result["economics"]["budget_impact_rub"] = 0
        result["economics"]["patients_year"] = 0
        scored = economic_score(result)
        self.assertEqual(scored["status"], "insufficient")
        self.assertIsNone(scored["score"])

    def test_screening_profile_is_explicit_and_scored(self):
        row = {
            "molecule_id": "mol_test",
            "display_name": "Testmol",
            "therapeutic_area": "oncology",
            "modality": "biologic",
            "max_phase": "2",
            "conditions": ["Non-small cell lung cancer"],
        }
        profile = _screening_profile(row, {"non-small cell lung cancer": 25})
        self.assertTrue(profile["screening"])
        assessed = assess(profile)
        self.assertEqual(assessed["mode"], "screening")
        scored = economic_score(assessed)
        self.assertEqual(scored["status"], "scored")
        self.assertGreaterEqual(scored["score"], 0)
        self.assertLessEqual(scored["score"], 100)
        self.assertEqual(scored["screening_discount"], 0.7)

    def test_real_profile_is_assessed(self):
        if not PROFILES.exists():
            self.skipTest("нет profiles.json")
        payload = json.loads(PROFILES.read_text(encoding="utf-8"))
        first = payload["profiles"][0]
        result = assess(first)
        self.assertEqual(result["status"], "assessed")
        self.assertEqual(result["condition"], "prostate")
        self.assertEqual(result["provenance"]["effect"].split(":")[0], "data")


if __name__ == "__main__":
    unittest.main()
