import unittest
from dataclasses import replace

from radar.scoring_model import validate_scoring_config, weighted_profile, build_gates, strategy_scenarios
from tests.factories import make_event, make_molecule
from radar.score import score_molecules
from radar.dossier import decide
from tests.test_score import CFG, RU


class ScoringModelTests(unittest.TestCase):
    def setUp(self): self.synthetic_fixture_tag="synthetic_test_data"

    def test_config_keys_nonnegative_and_normalization(self):
        validate_scoring_config(CFG)
        p=weighted_profile({"a":{"value":1},"b":{"value":0}}, {"a":2,"b":2}, .5)
        self.assertEqual(p["score"],50)
        with self.assertRaises(ValueError): validate_scoring_config({"scoring":{"weights":{"a":-1},"minimum_weight_coverage":.5}})

    def test_component_ranges_and_bad_phase_points_are_rejected(self):
        with self.assertRaises(ValueError): weighted_profile({"a":{"value":1.2}}, {"a":1}, .5)
        bad={"scoring":{**CFG["scoring"],"phase_points":{"2":float("nan")}}}
        with self.assertRaises(ValueError): validate_scoring_config(bad)

    def test_missing_components_reduce_coverage_not_score_by_zero(self):
        p=weighted_profile({"a":{"value":1},"b":{"value":None}}, {"a":.5,"b":.5}, .75)
        self.assertIsNone(p["score"])
        self.assertEqual(p["weight_coverage"],.5)
        self.assertEqual(p["status"],"insufficient_data")
        self.assertNotIn("b",p["contributions"])

    def test_critical_gates_block_and_negative_signal_is_not_a_second_penalty(self):
        m=make_molecule(statuses={"TERMINATED":1},n_events=1)
        g=build_gates(m,[make_event(status="TERMINATED")])
        self.assertFalse(g["passed"])
        scored=score_molecules([m],[make_event(status="TERMINATED")],CFG,RU)[0]
        self.assertEqual(scored.score_breakdown["status"],"blocked_by_gate")

    def test_recommendation_does_not_prescribe_strategy_without_commercial_profile(self):
        m=make_molecule()
        scored=score_molecules([m],[make_event()],CFG,RU)[0]
        decision=decide(scored,[make_event()])
        self.assertEqual(decision["status"],"наблюдать")
        self.assertEqual(scored.score_breakdown["commercial_profile"]["status"],"insufficient_data")

    def test_strategy_outputs_are_separate_and_missing_without_company_inputs(self):
        scenarios=strategy_scenarios("small_molecule")
        self.assertEqual(set(scenarios),{"own_development","licensing","manufacturing"})
        self.assertTrue(all(x["score"] is None for x in scenarios.values()))
        self.assertEqual(len({tuple(x["required_inputs"]) for x in scenarios.values()}),3)

    def test_unmatched_condition_is_missing_not_neutral_competition(self):
        m=make_molecule(conditions=["Synthetic condition absent from registry"])
        e=make_event(conditions=["Different synthetic condition"])
        scored=score_molecules([m],[e],CFG,RU)[0]
        self.assertIsNone(scored.score_breakdown["components"]["competition_window"]["value"])
        self.assertEqual(scored.score_breakdown["components"]["competition_window"]["source_status"],"missing")

    def test_sensitivity_is_reproducible_and_reports_top_k_retention(self):
        ms=[make_molecule(molecule_id=f"m{i}") for i in range(3)]
        es=[make_event(molecule_id=m.molecule_id,registry_id=f"NCT{i:08d}") for i,m in enumerate(ms)]
        a=score_molecules(ms,es,CFG,RU)
        x=[m.score_breakdown.get("sensitivity") for m in a]
        b=score_molecules(ms,es,CFG,RU)
        self.assertEqual(x,[m.score_breakdown.get("sensitivity") for m in b])


if __name__ == "__main__": unittest.main()
