import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.market import compute  # noqa: E402

MULT = {
    "low": {"access_rate": 0.7, "share": 0.5, "price": 0.8},
    "base": {"access_rate": 1.0, "share": 1.0, "price": 1.0},
    "high": {"access_rate": 1.2, "share": 1.5, "price": 1.15},
}


class MarketTests(unittest.TestCase):
    def base(self, **over):
        data = {
            "population_patients": 1000,
            "eligible_fraction": 0.5,
            "access_rate": 0.6,
            "share": 0.2,
            "months": 6,
            "packs_per_month": 1,
            "price_per_pack_rub": 40000,
            "launch_year": 2028,
        }
        data.update(over)
        return data

    def test_base_scenario_matches_hand_calculation(self):
        out = compute(self.base(), MULT)
        self.assertTrue(out["ok"])
        self.assertEqual(out["cohort_patients"], 500)
        base = out["scenarios"]["base"]
        self.assertEqual(base["patients_treated"], 60)
        self.assertEqual(base["packs"], 360)
        self.assertEqual(base["revenue_rub"], 14_400_000)

    def test_scenarios_are_ordered(self):
        out = compute(self.base(), MULT)
        rev = {k: v["revenue_rub"] for k, v in out["scenarios"].items()}
        self.assertLess(rev["low"], rev["base"])
        self.assertLess(rev["base"], rev["high"])

    def test_missing_inputs_are_reported_not_guessed(self):
        out = compute(self.base(population_patients=None), MULT)
        self.assertFalse(out["ok"])
        self.assertIn("population_patients", out["missing"])

    def test_template_card_example(self):
        """Пример из «Карточка препарата Пример.xlsx»: 120 × 30% × 13 × 350 000."""
        out = compute(
            {
                "population_patients": 120,
                "eligible_fraction": 1.0,
                "access_rate": 1.0,
                "share": 0.3,
                "months": 12,
                "packs_per_month": 13 / 12,
                "price_per_pack_rub": 350000,
                "launch_year": 2029,
            },
            {
                "low": {"access_rate": 1.0, "share": 0.5, "price": 1.0},
                "base": {"access_rate": 1.0, "share": 1.0, "price": 1.0},
                "high": {"access_rate": 1.0, "share": 1.5, "price": 1.0},
            },
        )
        self.assertEqual(out["scenarios"]["base"]["patients_treated"], 36)
        self.assertEqual(out["scenarios"]["base"]["packs"], 468)
        self.assertEqual(out["scenarios"]["base"]["revenue_rub"], 163_800_000)
        self.assertEqual(out["scenarios"]["low"]["revenue_mln_rub"], 81.9)
        self.assertEqual(out["scenarios"]["high"]["revenue_mln_rub"], 245.7)

    def test_sensitivity_per_share_point(self):
        out = compute(self.base(), MULT)
        # 1 п.п. = 500 * 0.6 * 0.01 = 3 пациента; 3 * 6 * 40000 = 720 000
        self.assertEqual(out["sensitivity"]["revenue_per_1pp_share_rub"], 720_000)

    def test_rates_are_bounded_and_scenario_multipliers_cannot_exceed_one(self):
        out = compute(self.base(), MULT)
        self.assertEqual(out["scenarios"]["high"]["access_rate"], 0.72)
        self.assertEqual(out["scenarios"]["high"]["share"], 0.3)
        with self.assertRaises(ValueError):
            compute(self.base(eligible_fraction=1.1), MULT)
        with self.assertRaises(ValueError):
            compute(self.base(months=-1), MULT)


if __name__ == "__main__":
    unittest.main()
