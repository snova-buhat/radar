import unittest
from radar.econ.regimens import RegimenSpec, calculate_regimen


class RegimenTests(unittest.TestCase):
    def test_fixed_course_partial_cycle_and_pack_rounding(self):
        r = calculate_regimen(RegimenSpec("fixed_course", 100, 30, 40, doses_per_cycle=1,
                                          cycle_days=30, duration_months=1.5))
        self.assertAlmostEqual(r["packs_per_patient"], 3.044)

    def test_cyclic_mode_uses_cycles_and_rounds_each_cycle(self):
        r = calculate_regimen(RegimenSpec("cyclic", 10, 10, 15, doses_per_cycle=1, fixed_cycles=2))
        self.assertEqual(r["packs_per_patient"], 4)

    def test_treatment_until_discontinuation_requires_persistence(self):
        missing = calculate_regimen(RegimenSpec("until_discontinuation", 1, 1, 1, doses_per_cycle=1))
        self.assertIn("persistence_curve", missing["missing"])
        r = calculate_regimen(RegimenSpec("until_discontinuation", 1, 1, 1, doses_per_cycle=1,
                                          persistence=(1, .5)))
        self.assertEqual(r["packs_per_patient"], 1.5)

    def test_combination_and_weight_or_bsa_dose(self):
        c = RegimenSpec("combination", None, None, None, components=(
            RegimenSpec("cyclic", 10, 100, None, doses_per_cycle=1, fixed_cycles=1, body_weight_kg=50, dose_per_kg=2),
            RegimenSpec("cyclic", 20, 100, None, doses_per_cycle=1, fixed_cycles=1, bsa_m2=2, dose_per_m2=50)))
        r = calculate_regimen(c)
        self.assertEqual(r["packs_per_patient"], 2)
        self.assertEqual(r["cost_per_patient"], 30)

    def test_unknown_weight_parameters_remain_missing(self):
        r = calculate_regimen(RegimenSpec("cyclic", 10, 100, None, doses_per_cycle=1,
                                          fixed_cycles=1, body_weight_kg=50))
        self.assertIn("dose_per_kg", r["missing"])


if __name__ == "__main__":
    unittest.main()
