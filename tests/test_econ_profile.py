"""Tests for the generic, economics-only profile adapter."""
import unittest

from radar.econ.economic_profile import summarize_economic_profile
from radar.econ.cohort_model import RegionParams, calc_regional_funnel, calc_regional_budget
from radar.econ.econ_engine import CohortParams, RegimenCostParams


class EconomicProfileTests(unittest.TestCase):
    def test_empty_profile_is_explicitly_unavailable(self):
        result = summarize_economic_profile(
            annual_cohort_size=100,
            candidate_revenue_by_year_rub=[1_000_000, 2_000_000],
        )
        self.assertEqual(result["procurement"]["status"], "not_provided")
        self.assertEqual(result["oms_vmp"]["status"], "not_provided")
        self.assertEqual(result["company_routes"]["status"], "not_provided")
        self.assertFalse(result["economic_scope"]["clinical_model_changed"])

    def test_invalid_tariff_year_rejected(self):
        with self.assertRaises(ValueError):
            summarize_economic_profile(
                annual_cohort_size=100,
                candidate_revenue_by_year_rub=[],
                tariff_year=1800,
            )

    def test_oms_layer_when_drug_is_in_tariff_does_not_double_count(self):
        result = summarize_economic_profile(
            annual_cohort_size=100,
            candidate_revenue_by_year_rub=[],
            oms_vmp={
                "include_drug_in_ksg": True,
                "drug_cost_rub": 100_000,
                "ksg_or_vmp_tariff_rub": 250_000,
                "brca_ngs_test_rub": 10_000,
                "radiation_or_surgery_rub": 20_000,
            },
            tariff_year=2026,
        )
        self.assertEqual(result["oms_vmp"]["total_payer_cost_rub"], 280_000)
        self.assertTrue(result["oms_vmp"]["drug_double_counting_excluded"])

    def test_market_records_need_inn(self):
        with self.assertRaises(ValueError):
            summarize_economic_profile(
                annual_cohort_size=100,
                candidate_revenue_by_year_rub=[],
                procurement_records=[],
            )

    def test_region_specific_tariff_is_not_double_counted(self):
        base = CohortParams(cohort_total=100, test_coverage=1, mutation_rate=1,
                            clinical_eligibility=1, therapy_access=1, market_share=1)
        profiles = [RegionParams("R1", 1.0, tariff_rub=500_000, tariff_year=2026,
                                 tariff_source="official tariff agreement")]
        funnel = calc_regional_funnel(base, profiles)
        regimen = RegimenCostParams("X", 100, 100, 28, 1000, survival_curve=[1.0])
        budget = calc_regional_budget(funnel, regimen, 1)
        row = budget["by_region"][0]
        self.assertEqual(row["cost_per_patient_rub"], 500_000)
        self.assertEqual(row["payer_cost_basis"], "tariff_includes_costs")
        self.assertEqual(row["tariff_source"], "official tariff agreement")

    def test_generic_deterministic_model_returns_patient_pack_cer_icer_ltv_scenarios(self):
        regimen_a = {"name": "A", "dose_per_cycle_mg": 100, "pack_strength_mg": 100,
                     "cycle_length_days": 28, "contract_price_rub": 10_000,
                     "survival_curve": [1.0, 0.5], "admin_monitoring_per_cycle_rub": 0}
        regimen_b = {"name": "B", "dose_per_cycle_mg": 100, "pack_strength_mg": 100,
                     "cycle_length_days": 28, "contract_price_rub": 8_000,
                     "survival_curve": [1.0, 0.5], "admin_monitoring_per_cycle_rub": 0}
        result = summarize_economic_profile(
            annual_cohort_size=1_000,
            candidate_revenue_by_year_rub=[],
            market_share=0.2, access_share=0.5, eligible_share=0.5,
            candidate_regimen=regimen_a, comparator_regimen=regimen_b,
            candidate_effect=2.0, comparator_effect=1.0, effect_unit="QALY",
            forecast_years=5, uptake_years=2,
        )["deterministic_model"]
        self.assertEqual(set(result["scenarios"]), {"low", "base", "high"})
        base = result["scenarios"]["base"]
        self.assertGreater(base["patients_per_year_at_full_uptake"], 0)
        self.assertGreater(base["packs_per_year_at_full_uptake"], 0)
        self.assertIn("icer_rub", base["cer_icer"])
        self.assertGreater(base["ltv_company_gross_rub"], 0)

    def test_invalid_model_effect_unit_rejected(self):
        regimen = {"name": "A", "dose_per_cycle_mg": 100, "pack_strength_mg": 100,
                   "cycle_length_days": 28, "contract_price_rub": 10_000,
                   "survival_curve": [1.0]}
        with self.assertRaises(ValueError):
            summarize_economic_profile(
                annual_cohort_size=100, candidate_revenue_by_year_rub=[],
                candidate_regimen=regimen, comparator_regimen=regimen,
                candidate_effect=1, comparator_effect=1, effect_unit="nonsense")

    def test_pre_filtered_cohort_cannot_receive_eligibility_fraction_again(self):
        regimen = {"name":"A", "dose_per_cycle_mg":100, "pack_strength_mg":100,
                   "cycle_length_days":28, "contract_price_rub":10000, "survival_curve":[1.0]}
        with self.assertRaises(ValueError):
            summarize_economic_profile(annual_cohort_size=100, candidate_revenue_by_year_rub=[],
                candidate_regimen=regimen, comparator_regimen=regimen, candidate_effect=1,
                comparator_effect=1, cohort_basis="already_eligible_population", eligible_share=.5)

    def test_routes_are_calculated_only_with_explicit_profiles(self):
        result = summarize_economic_profile(
            annual_cohort_size=100,
            candidate_revenue_by_year_rub=[10_000_000, 20_000_000],
            route_profiles={"own": {"route": "own", "dev_cost_rub": 100_000}},
            launch_year=2030,
            current_year=2028,
            product_lifetime_years=2,
            phase_pos=0.5,
        )
        self.assertEqual(result["company_routes"]["status"], "calculated")
        self.assertIn("own", result["company_routes"]["routes"])


if __name__ == "__main__":
    unittest.main()
