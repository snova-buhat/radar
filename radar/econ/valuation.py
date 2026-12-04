"""
valuation.py (v3) — п.2: экономика компании. COGS, роялти, CAPEX, перенос технологии, налог, дисконтирование,
NPV и rNPV (вероятность успеха по фазе). Все ставки — ДОПУЩЕНИЯ, заменить данными компании и источниками.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Dict, List, Optional, Any

PHASE_POS = {0: 0.04, 1: 0.05, 2: 0.10, 3: 0.45, 4: 0.85, 5: 1.0}   # P(одобрение) по фазе — ОЦЕНКА, заменить источником


@dataclass
class RouteEconomics:
    route: str                                  # own | license | manufacture
    revenue_share: float = 1.0                  # доля выручки продукта, остающаяся у компании
    cogs_share: float = 0.35
    royalty_rate: float = 0.0
    upfront_rub: float = 0.0                    # платёж при подписании (вероятность 1)
    milestones_rub: float = 0.0                 # при регистрации
    dev_cost_rub: float = 0.0                   # разработка до запуска (вероятность 1)
    capex_rub: float = 0.0                      # после регистрации, в год перед запуском
    tech_transfer_cost_rub: float = 0.0
    opex_fixed_per_year_rub: float = 0.0
    tax_rate: float = 0.20
    discount_rate: float = 0.15
    product_lifetime_years: int = 10
    loe_year: Optional[int] = None              # потеря эксклюзивности — снижение выручки
    loe_revenue_factor: float = 0.5


def _cashflows(rev_by_year, launch_year, now, phase_rank, e: RouteEconomics, pos, scale):
    last = launch_year + e.product_lifetime_years - 1
    rows = []
    for y in range(now, last + 1):
        t = y - now
        df = (1 + e.discount_rate) ** (-t)
        cf_certain = cf_success = 0.0
        if y == now:
            cf_certain -= e.upfront_rub
        if y < launch_year:
            cf_certain -= e.dev_cost_rub / max(1, launch_year - now)
            if y == launch_year - 1 or launch_year == now:
                cf_success -= e.capex_rub + e.tech_transfer_cost_rub + e.milestones_rub
        else:
            i = y - launch_year
            rev = (rev_by_year[min(i, len(rev_by_year) - 1)] if rev_by_year else 0.0) * scale * e.revenue_share
            if e.loe_year and y >= e.loe_year:
                rev *= e.loe_revenue_factor
            ebit = rev * (1 - e.royalty_rate - e.cogs_share) - e.opex_fixed_per_year_rub
            cf_success += ebit - max(0.0, ebit) * e.tax_rate
        rows.append({"year": y, "certain_cf": cf_certain, "success_cf": cf_success, "df": df,
                     "risked_cf": cf_certain + cf_success * pos, "unrisked_cf": cf_certain + cf_success})
    return rows


def _npv(rows, key):
    return sum(r[key] * r["df"] for r in rows)


def calc_company_valuation(revenue_by_year_rub: List[float], launch_year: int, current_year: int, phase_rank: int,
                           econ: RouteEconomics, pos: Optional[float] = None, trace=None) -> Dict[str, Any]:
    """revenue_by_year_rub — выручка продукта по годам с года запуска (из econ_engine). Годы за пределами списка = последний год."""
    p = PHASE_POS[phase_rank] if pos is None else pos
    base_rows = _cashflows(revenue_by_year_rub, launch_year, current_year, phase_rank, econ, p, 1.0)
    rnpv, npv = _npv(base_rows, "risked_cf"), _npv(base_rows, "unrisked_cf")

    def f(s):
        return _npv(_cashflows(revenue_by_year_rub, launch_year, current_year, phase_rank, econ, p, s), "risked_cf")
    mult = None
    if rnpv >= 0:
        mult = 0.0 if f(0.0) >= 0 else None
        if mult is None:
            lo, hi = 0.0, 1.0
            for _ in range(60):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if f(mid) < 0 else (lo, mid)
            mult = hi
    else:
        lo, hi = 1.0, 2.0
        while f(hi) < 0 and hi < 200:
            lo, hi = hi, hi * 2
        if f(hi) >= 0:
            for _ in range(60):
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if f(mid) < 0 else (lo, mid)
            mult = hi
    peak = max(revenue_by_year_rub) if revenue_by_year_rub else 0.0
    cum, payback = 0.0, None
    for r in base_rows:
        cum += r["risked_cf"]
        if payback is None and cum >= 0 and r["year"] >= launch_year:
            payback = r["year"]
    out = {"route": econ.route, "pos_to_approval": p, "pos_tag": "оценка", "npv_unrisked_rub": round(npv, 2), "rnpv_rub": round(rnpv, 2),
           "breakeven_revenue_multiplier": round(mult, 6) if mult is not None else None,
           "min_peak_revenue_for_rnpv_zero_rub": round(mult * peak, 2) if mult is not None else None,
           "payback_year": payback, "discount_rate": econ.discount_rate,
           "cash_flows": [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items()} for r in base_rows], "data_tag": "оценка"}
    if trace:
        trace.add(f"rNPV ({econ.route})", "Σ[(CF_certain + PoS×CF_success)/(1+r)^t]",
                  {"pos": p, "discount": econ.discount_rate, "peak_revenue": peak}, out["rnpv_rub"])
    return out


def default_route_profiles() -> Dict[str, RouteEconomics]:
    """ШАБЛОН для демо: ВСЕ числа — плейсхолдеры (оценка). Для защиты заменить данными компании/договоров."""
    return {
        "own": RouteEconomics("own", cogs_share=0.30, dev_cost_rub=400e6, capex_rub=150e6, tech_transfer_cost_rub=0, opex_fixed_per_year_rub=10e6),
        "license": RouteEconomics("license", cogs_share=0.30, royalty_rate=0.10, upfront_rub=30e6, milestones_rub=50e6,
                                  capex_rub=80e6, tech_transfer_cost_rub=20e6, opex_fixed_per_year_rub=5e6),
        "manufacture": RouteEconomics("manufacture", revenue_share=0.15, cogs_share=0.55, capex_rub=60e6, tech_transfer_cost_rub=15e6,
                                      opex_fixed_per_year_rub=2e6),
    }
