"""
pharmacoecon.py (v3) — п.1 (затраты после терапии), п.7 (ICER по годам), п.8 (RMST, QALY, дисконтирование, CI → PSA,
тип сравнения), п.9 (НЯ и отмены — через RegimenCostParams.adverse_events), п.10 (RDI/остатки — через RegimenCostParams).
Все кривые выживаемости — экспоненциальные по медиане (ДОПУЩЕНИЕ постоянного риска); если есть КМ-кривая — подставьте её.
"""
from __future__ import annotations
import math, random
from dataclasses import dataclass, replace, field
from typing import Dict, List, Optional, Tuple, Any, Literal
from .outcomes import CurveSpec, GeneralArmEvidence
from .econ_engine import (RegimenCostParams, EfficacyParams, calc_cer_icer, calc_packs_per_cycle, calc_payer_price,
                         _base_curve, _patient_cycles_per_month, _one_off, DAYS_PER_MONTH)


@dataclass
class ArmEvidence:
    name: str
    os_median_months: float
    pfs_median_months: float
    os_ci: Optional[Tuple[float, float]] = None      # 95% ДИ медианы (для PSA)
    pfs_ci: Optional[Tuple[float, float]] = None
    orr: Optional[float] = None
    orr_n: Optional[int] = None
    u_pf: float = 0.80                               # вес качества жизни до прогрессии (оценка)
    u_pp: float = 0.65                               # после прогрессии (оценка)
    source: Optional[str] = None
    as_of: Optional[str] = None
    population: str = ""

    def __post_init__(self):
        for name in ("os_median_months", "pfs_median_months"):
            value = getattr(self, name)
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} должен быть конечным и > 0")
        for name in ("os_ci", "pfs_ci"):
            ci = getattr(self, name)
            if ci is not None and (len(ci) != 2 or not (0 < ci[0] <= ci[1]) or not all(math.isfinite(x) for x in ci)):
                raise ValueError(f"{name} должен быть парой конечных положительных границ")
        for name in ("u_pf", "u_pp"):
            value = getattr(self, name)
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError(f"{name} должен быть в диапазоне 0..1")
        if self.orr is not None and (not math.isfinite(self.orr) or not 0 <= self.orr <= 1):
            raise ValueError("orr должен быть в диапазоне 0..1")
        if self.orr_n is not None and self.orr_n <= 0:
            raise ValueError("orr_n должен быть > 0")

    def general(self) -> GeneralArmEvidence:
        """Оболочка OS/PFS → универсальная модель (2 состояния: до прогрессии, после; плюс «жив»)."""
        return GeneralArmEvidence(self.name, [CurveSpec("PFS", "exp", self.pfs_median_months, ci=self.pfs_ci),
                                              CurveSpec("OS", "exp", self.os_median_months, ci=self.os_ci)],
                                  [self.u_pf, self.u_pp], ["без прогрессии", "после прогрессии"],
                                  orr=self.orr, orr_n=self.orr_n, source=self.source, as_of=self.as_of, population=self.population)


@dataclass
class SubsequentCosts:
    """Затраты ПОСЛЕ прекращения терапии на каждый месяц жизни (п.1) — для обеих ветвей."""
    next_line_cost_per_month_rub: float = 0.0
    share_receiving_next_line: float = 0.0
    palliative_cost_per_month_rub: float = 0.0


def _S(median: float, t_months: float) -> float:
    return 0.5 ** (t_months / median)


def _arm_general(ev) -> GeneralArmEvidence:
    return ev.general() if hasattr(ev, "general") else ev


def evaluate_arm(r: RegimenCostParams, ev, sub: SubsequentCosts, horizon_years: float = 2.0,
                 discount_rate: float = 0.05, price_index: float = 1.0) -> Dict[str, Any]:
    """LY/QALY (RMST на горизонте, дисконт.) и затраты: терапия + разовые + вне терапии + ведение состояний.
    ev — ArmEvidence (OS/PFS) или GeneralArmEvidence (любая нозология)."""
    g = _arm_general(ev)
    if not math.isfinite(horizon_years) or horizon_years <= 0:
        raise ValueError("horizon_years должен быть конечным и > 0")
    if not math.isfinite(discount_rate) or discount_rate <= -1:
        raise ValueError("discount_rate должен быть конечным и > -1")
    if not math.isfinite(price_index) or price_index < 0:
        raise ValueError("price_index должен быть конечным и >= 0")
    if len(g.utilities) != len(g.curves):
        raise ValueError("число utilities должно совпадать с числом кривых состояний")
    H = int(round(horizon_years * 12))
    if H < 1:
        raise ValueError("горизонт должен покрывать хотя бы один месяц")
    if price_index != 1.0:
        r = replace(r, contract_price_rub=r.contract_price_rub * price_index)
    curve, _ = _base_curve(r)
    cyc = _patient_cycles_per_month(curve, r.cycle_length_days, H)
    cpm = DAYS_PER_MONTH / r.cycle_length_days
    ppc, pay = calc_packs_per_cycle(r), calc_payer_price(r)
    n = len(g.curves)
    sc = g.state_cost_per_month_rub or [0.0] * n
    ly = qaly = drug = admin = post = state_cost = m_on = m_off = 0.0
    for m in range(H):
        df = (1 + discount_rate) ** (-(m + 0.5) / 12)
        c0, c1 = g.nested_at(m), g.nested_at(m + 1)
        c = [(a + b) / 2 for a, b in zip(c0, c1)]
        occ = [c[0]] + [c[i] - c[i - 1] for i in range(1, n)]
        alive = c[-1]
        ly += alive / 12 * df
        qaly += sum(o * u for o, u in zip(occ, g.utilities)) / 12 * df
        state_cost += sum(o * k for o, k in zip(occ, sc)) * df
        on = min(cyc[m] / cpm, alive)
        off = max(0.0, alive - on)
        drug += cyc[m] * ppc * pay * df
        admin += cyc[m] * r.admin_monitoring_per_cycle_rub * df
        post += off * (sub.share_receiving_next_line * sub.next_line_cost_per_month_rub + sub.palliative_cost_per_month_rub) * df
        m_on += on; m_off += off
    one_off = _one_off(r) * (1 + discount_rate) ** (-0.5 / 12)
    return {"name": g.name, "ly": ly, "qaly": qaly, "drug_rub": drug, "admin_rub": admin, "one_off_rub": one_off,
            "post_treatment_rub": post, "state_management_rub": state_cost,
            "total_rub": drug + admin + one_off + post + state_cost,
            "months_on_treatment": m_on, "months_off_treatment": m_off, "orr": g.orr}


def _blend(arms: List[Dict[str, Any]], w: List[float]) -> Dict[str, float]:
    keys = ("ly", "qaly", "total_rub", "post_treatment_rub")
    out = {k: sum(wi * a[k] for wi, a in zip(w, arms)) for k in keys}
    orrs = [(wi, a["orr"]) for wi, a in zip(w, arms) if a["orr"] is not None]
    out["orr"] = sum(wi * o for wi, o in orrs) / sum(wi for wi, _ in orrs) if orrs else None
    return out


def evaluate_cea_full(
    new: Tuple[RegimenCostParams, ArmEvidence, SubsequentCosts],
    comps: List[Tuple[RegimenCostParams, ArmEvidence, SubsequentCosts, float]],   # (схема, данные, затраты после, вес)
    gdp_per_capita_rub: float, horizon_years: float = 2.0, discount_rate: float = 0.05,
    comp_price_index: float = 1.0, new_price_index: float = 1.0,
    comparison_type: Literal["direct_rct", "indirect", "single_arm"] = "indirect",
    comparability_checks: Optional[Dict[str, bool]] = None, wtp_multiplier: float = 3.0,
) -> Dict[str, Any]:
    if not comps:
        raise ValueError("нужна хотя бы одна схема сравнения")
    weights = [c[3] for c in comps]
    if any(not math.isfinite(w) or w < 0 for w in weights) or abs(sum(weights) - 1.0) > 1e-6:
        raise ValueError("веса схем сравнения должны быть конечными, неотрицательными и давать 1")
    a_new = evaluate_arm(*new, horizon_years, discount_rate, new_price_index)
    a_cmp = [evaluate_arm(r, e, s, horizon_years, discount_rate, comp_price_index) for r, e, s, _ in comps]
    cmp_ = _blend(a_cmp, [c[3] for c in comps])
    qal = calc_cer_icer(a_new["total_rub"], EfficacyParams(a_new["qaly"], "QALY", horizon_years),
                        cmp_["total_rub"], EfficacyParams(cmp_["qaly"], "QALY", horizon_years), gdp_per_capita_rub, None, wtp_multiplier)
    ly = calc_cer_icer(a_new["total_rub"], EfficacyParams(a_new["ly"], "LY", horizon_years),
                       cmp_["total_rub"], EfficacyParams(cmp_["ly"], "LY", horizon_years), gdp_per_capita_rub)
    max_price = None
    dE = qal["delta_effect"]
    if dE > 1e-9 and new_price_index > 0:
        c0 = evaluate_arm(new[0], new[1], new[2], horizon_years, discount_rate, 0.0)["total_rub"]
        slope = (a_new["total_rub"] - c0) / new_price_index
        if slope > 0:
            idx = (wtp_multiplier * gdp_per_capita_rub * dE + cmp_["total_rub"] - c0) / slope
            max_price = round(max(0.0, idx) * new[0].contract_price_rub, 2)
    warnings = []
    if comparison_type != "direct_rct":
        warnings.append("Непрямое/неконтролируемое сравнение: ICER ориентировочный (разные популяции, дизайн, сроки наблюдения).")
    for k, ok in (comparability_checks or {}).items():
        if not ok:
            warnings.append(f"Несопоставимо: {k}")
    orr_cer = None
    if a_new["orr"]:
        orr_cer = {"cost_per_responder_new_rub": round(a_new["total_rub"] / a_new["orr"], 2),
                   "cost_per_responder_comp_rub": round(cmp_["total_rub"] / cmp_["orr"], 2) if cmp_["orr"] else None,
                   "note": "CER по ORR; порога готовности платить для ORR нет"}
    return {"horizon_years": horizon_years, "discount_rate": discount_rate, "comparison_type": comparison_type, "warnings": warnings,
            "new": {k: round(v, 4) if isinstance(v, float) else v for k, v in a_new.items()},
            "comparator_blend": {k: (round(v, 4) if v is not None else None) for k, v in cmp_.items()},
            "icer_qaly": qal, "icer_ly": ly, "max_contract_price_at_wtp_rub": max_price, "orr_cer": orr_cer, "data_tag": "оценка"}


def icer_price_trajectory(new, comps, gdp, comp_price_index_by_year: List[float], **kw) -> List[Dict[str, Any]]:
    """Как меняется ICER, когда цена сравнения падает по годам (выход дженериков, п.5.3)."""
    out = []
    for y, idx in enumerate(comp_price_index_by_year, 1):
        r = evaluate_cea_full(new, comps, gdp, comp_price_index=idx, **kw)["icer_qaly"]
        out.append({"year_index": y, "comp_price_index": idx, "icer_rub": r["icer_rub"], "within_3x_gdp_threshold": r["within_3x_gdp_threshold"]})
    return out


def run_psa(new, comps, gdp, n_draws: int = 500, seed: int = 20260101, u_sd: float = 0.05, wtp_multiplier: float = 3.0, **kw) -> Dict[str, Any]:
    """Вероятностный анализ: медианы — логнормально по 95% ДИ, полезности — нормально (оценка). Seed фиксирован → воспроизводимо."""
    if not isinstance(n_draws, int) or n_draws <= 0:
        raise ValueError("n_draws должен быть положительным целым")
    if not math.isfinite(gdp) or gdp <= 0 or not math.isfinite(wtp_multiplier) or wtp_multiplier <= 0:
        raise ValueError("gdp и wtp_multiplier должны быть конечными и > 0")
    if not math.isfinite(u_sd) or u_sd < 0:
        raise ValueError("u_sd должен быть конечным и >= 0")
    rng = random.Random(seed)
    thr = wtp_multiplier * gdp
    dcs, des, nmb_pos = [], [], 0
    for _ in range(n_draws):
        n = (new[0], _arm_general(new[1]).draw(rng, u_sd), new[2])
        cs = [(r, _arm_general(e).draw(rng, u_sd), s, w) for r, e, s, w in comps]
        res = evaluate_cea_full(n, cs, gdp, wtp_multiplier=wtp_multiplier, **kw)
        dc, de = res["icer_qaly"]["delta_cost_rub"], res["icer_qaly"]["delta_effect"]
        dcs.append(dc); des.append(de)
        nmb_pos += (thr * de - dc) >= 0
    pct = lambda xs, q: sorted(xs)[int(q * (len(xs) - 1))]
    mdc, mde = sum(dcs) / n_draws, sum(des) / n_draws
    return {"n_draws": n_draws, "seed": seed, "mean_delta_cost_rub": round(mdc, 2), "mean_delta_qaly": round(mde, 4),
            "mean_icer_rub": round(mdc / mde, 2) if abs(mde) > 1e-9 else None,
            "delta_qaly_95ci": [round(pct(des, .025), 4), round(pct(des, .975), 4)],
            "delta_cost_95ci_rub": [round(pct(dcs, .025), 2), round(pct(dcs, .975), 2)],
            "wtp_multiplier": wtp_multiplier, "prob_cost_effective_at_3x_gdp": round(nmb_pos / n_draws, 3), "data_tag": "оценка"}
