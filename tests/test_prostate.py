import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.prostate import assumptions, cohort, econ, loader, scenarios  # noqa: E402


class LoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reg = loader.load_registry()

    def test_counts(self):
        counts = self.reg["meta"]["counts"]
        self.assertEqual(counts["trials"], 35)
        self.assertGreaterEqual(counts["drugs"], 25)
        self.assertGreaterEqual(counts["registration"], 15)
        self.assertGreaterEqual(counts["criteria"], 18)

    def test_olaparib_trials(self):
        t16 = next(t for t in self.reg["trials"] if t["id"] == "KI-16")
        t17 = next(t for t in self.reg["trials"] if t["id"] == "KI-17")
        self.assertEqual(t16["name"], "PROfound cohort A")
        self.assertEqual(t17["name"], "PROpel")
        self.assertEqual(scenarios.parse_pair(t16["endpoint_result"]), (7.4, 3.6))
        self.assertEqual(scenarios.parse_pair(t17["endpoint_result"]), (24.8, 16.6))
        self.assertAlmostEqual(scenarios.parse_hr(t16["endpoint_result"]), 0.34, places=2)

    def test_missing_codes_are_not_zero(self):
        t = next(t for t in self.reg["trials"] if t["id"] == "KI-16")
        self.assertIn("Не извлечено", t["pr"])
        self.assertNotEqual(t["pr"], 0)

    def test_registration_found(self):
        rows = [r for r in self.reg["registration"] if "олапариб" in r["regimen"].lower()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["grls_status"], "не сверен")


class CohortTests(unittest.TestCase):
    def test_base_values(self):
        out = cohort.compute(assumptions.defaults())
        mono = out["scenarios"]["monotherapy_hrr"]["patients_per_year"]
        combo = out["scenarios"]["combination_1l"]["patients_per_year"]
        self.assertAlmostEqual(mono["base"], 29.3, places=1)
        self.assertAlmostEqual(combo["base"], 1354.8, places=1)
        self.assertLess(mono["low"], mono["base"])
        self.assertLess(mono["base"], mono["high"])

    def test_funnel_is_monotonic(self):
        out = cohort.compute(assumptions.defaults())
        steps = out["scenarios"]["monotherapy_hrr"]["funnel"]
        values = [s["patients"] for s in steps]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_assumption_type_is_recorded(self):
        out = cohort.compute(assumptions.defaults())
        kinds = {s["key"]: s["kind"] for s in out["scenarios"]["monotherapy_hrr"]["funnel"]}
        self.assertEqual(kinds["incidence_2024"], "data")
        self.assertEqual(kinds["brca_share"], "assumption")

    def test_override_changes_result(self):
        params = assumptions.defaults()
        params["hrr_tested_share"]["value"] = 0.5
        out = cohort.compute(params)
        self.assertGreater(
            out["scenarios"]["monotherapy_hrr"]["patients_per_year"]["base"], 29.3
        )


class EconTests(unittest.TestCase):
    def setUp(self):
        self.params = econ.defaults()

    def test_regimen_cost(self):
        r = econ.regimen_monthly(self.params, with_partner=False)
        self.assertEqual(r["tablets_per_month"], 120)
        self.assertAlmostEqual(r["packs_per_month"], 2.143, places=3)
        self.assertEqual(r["total_monthly_rub"], 550714)

    def test_icer_matches_hand_calculation(self):
        out = econ.analyze(
            self.params,
            new_pfs_months=7.4,
            comparator_pfs_months=3.6,
            cohort_patients=29,
            with_partner=False,
        )
        self.assertEqual(out["incremental"]["cost_rub"], 3481284)
        self.assertAlmostEqual(out["incremental"]["effect_years"], 0.317, places=3)
        self.assertEqual(out["incremental"]["icer_rub_per_pfs_year"], 10993527)

    def test_budget_uses_cohort_and_share(self):
        out = econ.analyze(
            self.params,
            new_pfs_months=24.8,
            comparator_pfs_months=16.6,
            cohort_patients=1000,
            with_partner=True,
            comparator_monthly_rub=30000,
        )
        self.assertEqual(out["budget"]["patients_on_new"], 200)
        self.assertEqual(
            out["budget"]["impact_rub"],
            round(200 * out["incremental"]["cost_rub"]),
        )

    def test_missing_effect_does_not_divide_by_zero(self):
        out = econ.analyze(
            self.params,
            new_pfs_months=5.0,
            comparator_pfs_months=5.0,
            cohort_patients=10,
            with_partner=False,
        )
        self.assertIsNone(out["incremental"]["icer_rub_per_pfs_year"])


class ScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scen = scenarios.build_scenarios(loader.load_registry())

    def test_two_positionings(self):
        keys = {s["key"] for s in self.scen["scenarios"]}
        self.assertEqual(keys, {"monotherapy_hrr", "combination_1l"})

    def test_decisions(self):
        actions = {s["key"]: s["decision"]["action"] for s in self.scen["scenarios"]}
        self.assertEqual(actions["monotherapy_hrr"], "наблюдать")
        self.assertEqual(actions["combination_1l"], "лицензирование")

    def test_registration_attached(self):
        reg = self.scen["candidate"]["registration"]
        self.assertIn("Линпарза", reg["product"])
        self.assertEqual(reg["grls_status"], "не сверен")


if __name__ == "__main__":
    unittest.main()
