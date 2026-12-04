"""Тесты v3: по одному на пункт рецензии. pytest -q"""
import pytest
from dataclasses import replace
from radar.econ.econ_engine import *
from radar.econ.econ_engine import _patient_cycles_per_month
from radar.econ.provenance import Fact, FactLedger, Trace, explain_change
from radar.econ.cohort_model import *
from radar.econ.pharmacoecon import *
from radar.econ.valuation import *
from radar.econ.patent_and_decision import *
from radar.econ.procurement_and_tariffs import reconcile_demand_with_shipments


def reg(price=40000.0, curve=None, L=28, **kw):
    return RegimenCostParams("x", 100, 100, L, price, 0, 0, 0, survival_curve=curve or [1.0] * 6, **kw)


COH = dict(cohort_total=1000, test_coverage=.7, mutation_rate=.12, clinical_eligibility=.6, therapy_access=.6, market_share=.2)


# п.1 / п.8
def test_p1_post_treatment_costs_included_and_scale_with_survival():
    r = reg(curve=[1, .8, .6])
    sub = SubsequentCosts(80000, 0.5, 30000)
    short = evaluate_arm(r, ArmEvidence("a", 10, 4), sub)
    long_ = evaluate_arm(r, ArmEvidence("a", 24, 4), sub)
    assert long_["post_treatment_rub"] > short["post_treatment_rub"] > 0
    assert evaluate_arm(r, ArmEvidence("a", 10, 4), SubsequentCosts())["post_treatment_rub"] == 0


def test_p8_discounting_reduces_ly_and_qaly_below_ly():
    r, ev, s = reg(), ArmEvidence("a", 20, 8), SubsequentCosts()
    a0, a5 = evaluate_arm(r, ev, s, 2.0, 0.0), evaluate_arm(r, ev, s, 2.0, 0.05)
    assert a5["ly"] < a0["ly"] and a0["qaly"] < a0["ly"]


def test_p8_indirect_flag_and_psa_reproducible():
    new = (reg(60000), ArmEvidence("n", 20, 8, (16, 26), (6, 10), orr=.3), SubsequentCosts())
    comps = [(reg(30000), ArmEvidence("c", 14, 4, (11, 18), (3, 5), orr=.1), SubsequentCosts(), 1.0)]
    res = evaluate_cea_full(new, comps, 1.35e6, comparison_type="indirect", comparability_checks={"линия": False})
    assert len(res["warnings"]) == 2 and res["orr_cer"]["cost_per_responder_new_rub"] > 0
    p1, p2 = run_psa(new, comps, 1.35e6, n_draws=60), run_psa(new, comps, 1.35e6, n_draws=60)
    assert p1 == p2 and 0 <= p1["prob_cost_effective_at_3x_gdp"] <= 1


def test_icer_has_no_universal_wtp_threshold_by_default():
    result = calc_cer_icer(100, EfficacyParams(2, "QALY", 1), 80, EfficacyParams(1, "QALY", 1))
    assert result["icer_rub"] == 20
    assert result["wtp_threshold_rub_per_qaly"] is None
    explicit = calc_cer_icer(100, EfficacyParams(2, "QALY", 1), 80, EfficacyParams(1, "QALY", 1),
                             gdp_per_capita_rub=100, wtp_multiplier=2)
    assert explicit["wtp_threshold_rub_per_qaly"] == 200


# п.2
def test_p2_rnpv_breakeven_multiplier_zeroes_npv():
    e = RouteEconomics("license", royalty_rate=.1, upfront_rub=10e6, capex_rub=50e6, opex_fixed_per_year_rub=2e6)
    rev = [20e6] * 5
    v = calc_company_valuation(rev, 2030, 2026, 3, e)
    assert v["rnpv_rub"] < 0 and v["breakeven_revenue_multiplier"] > 1
    s = v["breakeven_revenue_multiplier"]
    assert abs(calc_company_valuation([x * s for x in rev], 2030, 2026, 3, e)["rnpv_rub"]) < 1e3


def test_p2_pos_scales_risked_value():
    e = RouteEconomics("own", cogs_share=.2)
    rev = [500e6] * 5
    hi = calc_company_valuation(rev, 2029, 2026, 3, e, pos=.9)["rnpv_rub"]
    lo = calc_company_valuation(rev, 2029, 2026, 3, e, pos=.1)["rnpv_rub"]
    assert hi > lo


def test_p2_decision_economic_gate():
    p = PatentAssessment("A", "a", None, 2020, False, None, "LOW", True, False)
    m = ManufacturingAssessment("small_molecule", True, True, 10, "LOW", False, "LOW")
    bad = {"own": dict(rnpv_rub=-5e8, npv_unrisked_rub=-4e8, breakeven_revenue_multiplier=40, min_peak_revenue_for_rnpv_zero_rub=9e8, pos_to_approval=.1)}
    d = evaluate_business_hypothesis(p, m, 2032, 2e7, True, "PHASE3", current_year=2026, valuations=bad)
    assert d["recommended_action"] == "Снизить приоритет" and d["economic_gate"]["rnpv_rub"] < 0
    ok = {"own": dict(bad["own"], rnpv_rub=5e7, breakeven_revenue_multiplier=.5)}
    assert evaluate_business_hypothesis(p, m, 2032, 2e7, True, "PHASE3", current_year=2026, valuations=ok)["recommended_action"].startswith("Собственная")
    legacy = evaluate_business_hypothesis(p, m, 2032, 2e7, True, "PHASE3", current_year=2026)
    assert any("допущение" in w for w in legacy["warnings"])


# п.3
def test_p3_pfs_curve_rejected_without_proxy_flag():
    with pytest.raises(ValueError):
        reg(curve_type="PFS")
    assert reg(curve_type="PFS", allow_pfs_proxy=True)


def test_p3_quick_range_and_ttd_from_pfs():
    r = RegimenCostParams("x", 100, 100, 28, 40000, 0, 0, 0, mpfs_months=6)
    c = calc_cycles_and_calendar(10, r)
    q = c["quick_range"]
    assert q["short"]["cost_per_patient_rub"] < q["base"]["cost_per_patient_rub"] < q["long"]["cost_per_patient_rub"]
    pfs = build_curve_from_median(6, 28, 8)
    ttd = ttd_from_pfs(pfs, 0.1)
    assert all(t <= p + 1e-12 for t, p in zip(ttd, pfs)) and all(a >= b - 1e-12 for a, b in zip(ttd, ttd[1:]))


# п.4
def test_p4_growth_blocked_when_indicator_differs():
    c = CohortParams(**COH, n_start_hist=100, n_end_hist=121, years_hist=2, apply_cagr_to_forecast=True,
                     hist_indicator="все РПЖ", cohort_indicator="мКРРПЖ")
    assert calc_patient_funnel(c)["growth_used"] == 0 and calc_patient_funnel(c)["warnings"]
    assert calc_patient_funnel(replace(c, allow_proxy_growth=True))["growth_used"] == pytest.approx(0.10)


def test_p4_stock_adds_starts_only_during_depletion():
    c = CohortParams(**COH, stock_cohort_total=5000, stock_depletion_years=2)
    r = run_three_scenarios(c, reg(48000, [1, .9]), EfficacyParams(2), reg(36000, [1, .9]), EfficacyParams(1), years=4)
    st = [y["starts"] for y in r["base"]["economics"]["years"]]
    assert st[0] > st[2] and st[2] == pytest.approx(st[3])


def test_p4_overlap_and_chain():
    u = combine_overlapping_groups({"BRCA": 100, "HRR": 150}, {frozenset(("BRCA", "HRR")): 60})
    assert u["union"] == 190 and u["double_counted_removed"] == 60
    ch = apply_chain(1000, [StageFilter("a", .5), StageFilter("b", .2)])
    assert ch[-1]["n_after"] == 100
    assert cagr_from_series({2021: 100, 2024: 133.1}) == pytest.approx(0.10, abs=1e-3)


# п.5
def test_p5_untested_vus_and_reserve():
    f = calc_patient_funnel(CohortParams(**{**COH, "test_coverage": .5}, vus_rate=.05))
    assert f["untested_patients"] == 500
    assert f["tested_patients"] == pytest.approx(f["biomarker_positive"] + f["vus_patients"] + f["tested_negative"])
    assert f["reserve_starts_if_full_testing"] > 0
    with pytest.raises(ValueError):
        CohortParams(**{**COH, "mutation_rate": .9}, vus_rate=.2)


# п.6
def test_p6_uptake_reduces_launch_year_and_mix_weights():
    base = calc_cycles_and_calendar(120, reg())
    ramp = calc_cycles_and_calendar(120, reg(), uptake=[0.1 * (i + 1) for i in range(10)])
    assert ramp["starts_in_launch_year"] < base["starts_in_launch_year"]
    a, b = ComparatorArm(reg(30000), EfficacyParams(1), .6), ComparatorArm(reg(50000), EfficacyParams(1), .4)
    cost, eff = blend_comparators([a, b], 2.0)
    assert cost == pytest.approx(.6 * calc_course_cost_per_patient(a.regimen, 2.0)["total_rub"] + .4 * calc_course_cost_per_patient(b.regimen, 2.0)["total_rub"])
    with pytest.raises(ValueError):
        blend_comparators([a], 2.0) if a.weight != 1 else (_ for _ in ()).throw(ValueError)


# п.7
def test_p7_generic_entry_worsens_icer_and_changes_bia():
    c = CohortParams(**COH)
    path = generic_price_path(4, 3, .5)
    assert path == [1, 1, .5, .5]
    flat = run_three_scenarios(c, reg(48000, [1, .9]), EfficacyParams(2), reg(36000, [1, .9]), EfficacyParams(1), years=4)["base"]
    drop = run_three_scenarios(c, reg(48000, [1, .9]), EfficacyParams(2), reg(36000, [1, .9]), EfficacyParams(1), years=4, comp_price_index=path)["base"]
    assert drop["icer_by_year"][3]["icer_rub"] > flat["icer_by_year"][3]["icer_rub"]
    assert drop["budget_impact_by_year_rub"][3] > flat["budget_impact_by_year_rub"][3]
    p = calc_cycles_and_calendar(100, reg(), years=2, price_index_by_year=[1.0, .5])
    assert p["years"][1]["price_index"] == .5


# п.9
def test_p9_ae_list_adds_cost_and_discontinuation():
    ae = [AdverseEvent("анемия", .2, 50000, discontinuation_rate=.05), AdverseEvent("нейтропения", .1, 30000, discontinuation_rate=.02)]
    r = reg(adverse_events=ae)
    assert calc_ae_cost_per_patient(r) == pytest.approx(.2 * 50000 + .1 * 30000)
    assert calc_course_cost_per_patient(r)["other_rub"] > calc_course_cost_per_patient(reg())["other_rub"]
    assert ae_discontinuation_total(r) == pytest.approx(.07)


# п.10
def test_p10_rdi_and_vial_sharing():
    r = RegimenCostParams("x", 600, 400, 28, 1000, 0, 0, 0, survival_curve=[1.0])
    assert calc_packs_per_cycle(r) == 2 and calc_wastage_mg_per_cycle(r) == 200
    shared = replace(r, vial_sharing=True, residual_wastage_pct=.05)
    assert calc_packs_per_cycle(shared) == pytest.approx(1.5 * 1.05)
    assert calc_packs_per_cycle(replace(r, relative_dose_intensity=.5)) == 1


# п.11–12
def test_p11_fact_audit_and_p12_trace_and_explain_change():
    L = FactLedger().add("a", Fact(1, source="s", as_of="2024-01-01", denominator="n=5", tag="наблюдение")).add("b", Fact(2)).add("c", Fact(3, note="метод"))
    au = L.audit()
    assert au["facts_with_gaps"] == 1 and au["gaps"][0]["name"] == "b" and au["observed"] == 1
    with pytest.raises(ValueError):
        Fact(1, tag="факт")
    t = Trace()
    c = calc_patient_funnel(CohortParams(**COH), t)
    assert t.steps[0]["result"] == pytest.approx(c["expected_starts_exact"], abs=1e-3)
    a = {"x": 1.0, "y": {"z": 10.0}}; b = {"x": 1.0, "y": {"z": 12.0}}
    assert explain_change(a, b) == [{"path": "y.z", "before": 10.0, "after": 12.0, "delta": 2.0, "delta_pct": 20.0}]


# п.13
def test_p13_reconcile_with_shipments():
    ship = {"by_year": [{"year": 2025, "packs": 1000}, {"year": 2026, "packs": 500}], "shipped_packs": 1500}
    r = reconcile_demand_with_shipments({2025: 1100, 2026: 900, 2027: 50}, ship, .25, {"A": 400, "B": 300}, 1.0)
    st = [x["status"] for x in r["by_year"]]
    assert st == ["OK", "РАСХОЖДЕНИЕ", "нет фактических данных"] and r["allocation"]["unallocated_remainder_packs"] == 800


# п.14
def test_p14_regions_sum_and_service_multiplier():
    c = CohortParams(**COH)
    rg = calc_regional_funnel(c, [RegionParams("Москва", .6, test_coverage=.9, service_cost_multiplier=1.3), RegionParams("Прочие", .4)])
    assert rg["total_starts"] != pytest.approx(calc_patient_funnel(c)["expected_starts_exact"])
    with pytest.raises(ValueError):
        calc_regional_funnel(c, [RegionParams("a", .5)])
    b = calc_regional_budget(rg, reg(admin_monitoring_per_cycle_rub=5000), 2.0)
    assert b["by_region"][0]["cost_per_patient_rub"] > b["by_region"][1]["cost_per_patient_rub"]


# п.15
def test_p15_ranges_drive_scenarios():
    rg = {"market_share": ParamRange(.1, .2, .3, "high"), "contract_price_rub": ParamRange(30000, 40000, 50000, "high")}
    sc = build_scenarios_from_ranges(rg)
    assert sc["low"] == {"market_share": .1, "contract_price_rub": 30000} and sc["high"]["market_share"] == .3
    assert build_scenarios_from_ranges({"x": ParamRange(1, 2, 3, "low")})["low"]["x"] == 3
    with pytest.raises(ValueError):
        ParamRange(3, 2, 1)
    r = run_three_scenarios(CohortParams(**COH), reg(40000, [1, .9]), EfficacyParams(2), reg(36000, [1, .9]), EfficacyParams(1), ranges=rg)
    assert r["low"]["economics"]["peak_company_revenue_rub"] < r["base"]["economics"]["peak_company_revenue_rub"] < r["high"]["economics"]["peak_company_revenue_rub"]
