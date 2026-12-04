"""
econ_engine.py  (v3)
Детерминированные фармакоэкономические расчёты (без LLM в математике).

v3 (пункты рецензии): 3 кривая TTD/PFS и диапазон быстрой оценки; 4 индикатор роста и поток+контингент;
5 непротестированные/VUS; 6 кривая внедрения и смесь препаратов сравнения; 7 траектория цены;
9 НЯ по типам и отмены; 10 RDI и остатки флаконов; 11–12 trace; 15 диапазоны вместо множителей.
Пункты 1, 8 (затраты после терапии, RMST/QALY, PSA) — в pharmacoecon.py; 2 (NPV) — в valuation.py.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field, replace
from typing import List, Dict, Optional, Literal, Any, Tuple

DAYS_PER_MONTH = 30.44
DAYS_PER_YEAR = 365.25
EPS = 1e-9

SCENARIO_MULTIPLIERS: Dict[str, Dict[str, float]] = {      # устаревший способ: оценка; см. ParamRange
    "low":  {"price_mult": 0.85, "share_mult": 0.65, "access_mult": 0.85},
    "base": {"price_mult": 1.00, "share_mult": 1.00, "access_mult": 1.00},
    "high": {"price_mult": 1.10, "share_mult": 1.35, "access_mult": 1.10},
}


def _check_share(name: str, v: float) -> None:
    if not math.isfinite(v) or not (0.0 <= v <= 1.0):
        raise ValueError(f"{name} должен быть конечным числом в диапазоне 0..1, получено {v}")


# ───────────────────────── Параметры ─────────────────────────
@dataclass
class CohortParams:
    """Воронка пациентов (Блок 1)."""
    cohort_total: int                    # ПОТОК: пациенты когорты за год (напр. впервые вышедшие на линию)
    test_coverage: float
    mutation_rate: float
    clinical_eligibility: float
    therapy_access: float
    market_share: float
    n_start_hist: Optional[int] = None
    n_end_hist: Optional[int] = None
    years_hist: Optional[int] = None
    apply_cagr_to_forecast: bool = False
    # п.5: результаты тестирования
    vus_rate: float = 0.0                # доля вариантов неопределённого значения среди протестированных
    # п.4: сопоставимость показателя роста и КОНТИНГЕНТ (накопленный пул на момент запуска)
    cagr: Optional[float] = None             # заданный/рассчитанный рост для прогноза (доля/год)
    hist_indicator: Optional[str] = None     # что именно измеряют n_start_hist/n_end_hist
    cohort_indicator: Optional[str] = None   # что описывает cohort_total
    allow_proxy_growth: bool = False         # разрешить перенос роста другого показателя (допущение)
    stock_cohort_total: float = 0.0          # ПУЛ уже существующих пациентов когорты на запуске
    stock_depletion_years: int = 3           # за сколько лет пул выбирается (допущение)

    def __post_init__(self):
        if not math.isfinite(self.cohort_total) or not math.isfinite(self.stock_cohort_total):
            raise ValueError("численности должны быть конечными числами")
        if self.cohort_total < 0 or self.stock_cohort_total < 0:
            raise ValueError("численности не могут быть отрицательными")
        if self.n_start_hist is not None and self.n_start_hist < 0:
            raise ValueError("n_start_hist не может быть отрицательным")
        if self.n_end_hist is not None and self.n_end_hist < 0:
            raise ValueError("n_end_hist не может быть отрицательным")
        if self.years_hist is not None and self.years_hist <= 0:
            raise ValueError("years_hist должен быть > 0")
        for n in ("test_coverage", "mutation_rate", "clinical_eligibility", "therapy_access", "market_share", "vus_rate"):
            _check_share(n, getattr(self, n))
        if self.mutation_rate + self.vus_rate > 1 + EPS:
            raise ValueError("mutation_rate + vus_rate не может превышать 1")
        if self.stock_depletion_years < 1:
            raise ValueError("stock_depletion_years >= 1")
        if self.cagr is not None and (not math.isfinite(self.cagr) or self.cagr <= -1):
            raise ValueError("cagr должен быть конечным и > -1")


@dataclass
class AdverseEvent:
    """НЯ по типам (п.9). Серьёзность (SAE) и степень тяжести (Grade) хранятся раздельно."""
    name: str
    grade3_rate: float                   # доля пациентов с Grade>=3 (от знаменателя КИ)
    cost_per_event_rub: float
    serious_rate: float = 0.0
    discontinuation_rate: float = 0.0    # доля отмен из-за этого НЯ
    related_to_treatment: bool = True

    def __post_init__(self):
        for n in ("grade3_rate", "serious_rate", "discontinuation_rate"):
            _check_share(n, getattr(self, n))


@dataclass
class RegimenCostParams:
    name: str
    dose_per_cycle_mg: float
    pack_strength_mg: float
    cycle_length_days: int
    contract_price_rub: float
    auction_discount: float = 0.05
    vat_rate: float = 0.10
    distributor_margin: float = 0.08
    survival_curve: List[float] = field(default_factory=list)   # S(k): доля ПРОДОЛЖАЮЩИХ ТЕРАПИЮ
    fixed_max_cycles: Optional[int] = None
    mpfs_months: Optional[float] = None
    diagnostics_cost_per_patient_rub: float = 0.0
    admin_monitoring_per_cycle_rub: float = 0.0
    ae_grade3_cost_per_patient_rub: float = 0.0     # суммарная оценка (если нет перечня НЯ)
    vmp_oms_extra_per_patient_rub: float = 0.0
    # п.3
    curve_type: Literal["TTD", "PFS", "MPFS_RECT"] = "TTD"
    allow_pfs_proxy: bool = False
    # п.10
    relative_dose_intensity: float = 1.0            # RDI: снижения/пропуски доз
    vial_sharing: bool = False                      # доступны остатки: упаковки дробятся
    residual_wastage_pct: float = 0.0               # потери при дроблении
    # п.9
    adverse_events: List[AdverseEvent] = field(default_factory=list)

    def __post_init__(self):
        if self.dose_per_cycle_mg <= 0:
            raise ValueError("dose_per_cycle_mg должен быть > 0")
        if self.pack_strength_mg <= 0:
            raise ValueError("pack_strength_mg должен быть > 0")
        if self.cycle_length_days <= 0:
            raise ValueError("cycle_length_days должен быть > 0")
        if self.contract_price_rub < 0:
            raise ValueError("contract_price_rub не может быть отрицательной")
        if self.vat_rate < 0 or self.distributor_margin >= 1:
            raise ValueError("vat_rate должен быть >= 0, distributor_margin — в [0; 1)")
        if self.fixed_max_cycles is not None and self.fixed_max_cycles < 1:
            raise ValueError("fixed_max_cycles должен быть >= 1")
        if self.mpfs_months is not None and self.mpfs_months <= 0:
            raise ValueError("mpfs_months должен быть > 0")
        for n in ("auction_discount", "distributor_margin", "residual_wastage_pct"):
            _check_share(n, getattr(self, n))
        if not (0 < self.relative_dose_intensity <= 1.0):
            raise ValueError("relative_dose_intensity должен быть в (0; 1]")
        if self.curve_type == "PFS" and not self.allow_pfs_proxy:
            raise ValueError("Кривая PFS не учитывает все причины отмены терапии. Задайте кривую TTD "
                             "(время до прекращения), ttd_from_pfs(...) или allow_pfs_proxy=True (допущение).")
        prev = 1.0
        for i, s in enumerate(self.survival_curve, 1):
            if not (0.0 <= s <= 1.0) or s > prev + EPS:
                raise ValueError(f"survival_curve: S({i})={s} нарушает 0<=S<=1 и невозрастание")
            prev = s


@dataclass
class EfficacyParams:
    effect_value: float
    effect_unit: Literal["LY", "QALY", "ORR"] = "QALY"
    horizon_years: float = 2.0


@dataclass
class ComparatorArm:
    """Схема сравнения с долей назначений (п.6)."""
    regimen: RegimenCostParams
    efficacy: EfficacyParams
    weight: float = 1.0


@dataclass
class ParamRange:
    """Диапазон параметра из источника вместо произвольного множителя (п.15)."""
    low: float
    base: float
    high: float
    better: Literal["high", "low"] = "high"   # при каком значении выручка выше
    source: Optional[str] = None
    tag: str = "оценка"

    def __post_init__(self):
        if not all(math.isfinite(x) for x in (self.low, self.base, self.high)):
            raise ValueError("ParamRange: границы должны быть конечными числами")
        if not (self.low <= self.base <= self.high):
            raise ValueError("ParamRange: нужно low <= base <= high")
        if self.better not in ("high", "low"):
            raise ValueError("better должен быть 'high' или 'low'")


# ───────────────────────── Блок 1 ─────────────────────────
def calc_cagr(n_start, n_end, years) -> Optional[float]:
    if not n_start or n_start <= 0 or n_end is None or not years or years <= 0:
        return None
    return (n_end / n_start) ** (1.0 / years) - 1.0


def growth_applicable(p: CohortParams) -> Tuple[bool, Optional[str]]:
    """Рост применим к когорте, только если измерен тот же показатель (правило руководства, п.2.1)."""
    if p.hist_indicator and p.cohort_indicator and p.hist_indicator != p.cohort_indicator and not p.allow_proxy_growth:
        return False, (f"CAGR измерен по «{p.hist_indicator}», а когорта — «{p.cohort_indicator}»: рост не применён "
                       "(разрешить: allow_proxy_growth=True как допущение)")
    return True, None


def calc_patient_funnel(p: CohortParams, trace=None) -> Dict[str, Any]:
    tested = p.cohort_total * p.test_coverage
    untested = p.cohort_total - tested
    positive = tested * p.mutation_rate
    vus = tested * p.vus_rate
    negative = tested - positive - vus
    eligible = positive * p.clinical_eligibility
    with_access = eligible * p.therapy_access
    starts = with_access * p.market_share
    full_test_starts = p.cohort_total * p.mutation_rate * p.clinical_eligibility * p.therapy_access * p.market_share
    k = p.test_coverage * p.mutation_rate * p.clinical_eligibility * p.therapy_access * p.market_share
    stock_starts = p.stock_cohort_total * k
    historical_cagr = calc_cagr(p.n_start_hist, p.n_end_hist, p.years_hist)
    cagr = p.cagr if p.cagr is not None else historical_cagr
    ok, warn = growth_applicable(p)
    growth_used = (cagr or 0.0) if (p.apply_cagr_to_forecast and ok) else 0.0
    if trace:
        trace.add("Воронка пациентов", "N×p_тест×p_мутация×p_критерии×p_доступ×s_назнач",
                  {"N": p.cohort_total, "p_test": p.test_coverage, "p_mut": p.mutation_rate, "p_crit": p.clinical_eligibility,
                   "p_access": p.therapy_access, "share": p.market_share}, round(starts, 4))
    return {
        "cohort_total": p.cohort_total,
        "tested_patients": round(tested, 1),
        "untested_patients": round(untested, 1),
        "biomarker_positive": round(positive, 1),
        "vus_patients": round(vus, 1),
        "tested_negative": round(negative, 1),
        "clinically_eligible": round(eligible, 1),
        "patients_with_access": round(with_access, 1),
        "expected_starts_year": round(starts, 1),
        "expected_starts_exact": starts,
        "reserve_starts_if_full_testing": round(full_test_starts - starts, 1),   # оценка: при той же частоте в непротестированных
        "stock_starts_total": round(stock_starts, 1),
        "stock_starts_exact": stock_starts,
        "cagr": round(cagr, 4) if cagr is not None else None,
        "growth_used": round(growth_used, 4),
        "warnings": [warn] if warn else [],
        "data_tag": "оценка",
    }


# ───────────────────────── Цены, дозирование, НЯ ─────────────────────────
def calc_net_price(r: RegimenCostParams) -> float:
    return round(r.contract_price_rub * (1 - r.auction_discount) / (1 + r.vat_rate) * (1 - r.distributor_margin), 2)


def calc_payer_price(r: RegimenCostParams) -> float:
    return round(r.contract_price_rub * (1 - r.auction_discount), 2)


def calc_packs_per_cycle(r: RegimenCostParams):
    """Упаковок на цикл. Без дробления флаконов — округление вверх (потери); с дроблением — дробное + остаточные потери.
    RDI уменьшает фактическую дозу (снижения/пропуски)."""
    dose = r.dose_per_cycle_mg * r.relative_dose_intensity
    if r.vial_sharing:
        return dose / r.pack_strength_mg * (1 + r.residual_wastage_pct)
    return math.ceil(dose / r.pack_strength_mg - EPS)


def calc_wastage_mg_per_cycle(r: RegimenCostParams) -> float:
    """Потери действующего вещества за цикл (мг): купленное − введённое."""
    ppc = calc_packs_per_cycle(r)
    return max(0.0, ppc * r.pack_strength_mg - r.dose_per_cycle_mg * r.relative_dose_intensity)


def calc_ae_cost_per_patient(r: RegimenCostParams) -> float:
    return r.ae_grade3_cost_per_patient_rub + sum(a.grade3_rate * a.cost_per_event_rub for a in r.adverse_events)


def _one_off(r: RegimenCostParams) -> float:
    return r.diagnostics_cost_per_patient_rub + calc_ae_cost_per_patient(r) + r.vmp_oms_extra_per_patient_rub


def calc_cycle_and_monthly_cost(r: RegimenCostParams, use_net_price: bool = False) -> Dict[str, float]:
    ppc = calc_packs_per_cycle(r)
    price = calc_net_price(r) if use_net_price else r.contract_price_rub
    cycle = ppc * price
    return {"packs_per_cycle": round(ppc, 4), "unit_price_rub": round(price, 2),
            "cycle_drug_cost_rub": round(cycle, 2),
            "monthly_drug_cost_rub": round(cycle * DAYS_PER_MONTH / r.cycle_length_days, 2)}


# ───────────────────────── Кривые терапии (п.3, п.9) ─────────────────────────
def build_curve_from_median(median_months: float, cycle_days: int, n_cycles: int) -> List[float]:
    """Экспоненциальная кривая по медиане: S(k)=0.5^((k−1)·L/30,44/медиана). ДОПУЩЕНИЕ о постоянном риске."""
    if not math.isfinite(median_months) or median_months <= 0:
        raise ValueError("median_months должен быть конечным и > 0")
    if not isinstance(cycle_days, int) or cycle_days <= 0 or not isinstance(n_cycles, int) or n_cycles <= 0:
        raise ValueError("cycle_days и n_cycles должны быть положительными целыми")
    return [0.5 ** ((k - 1) * cycle_days / DAYS_PER_MONTH / median_months) for k in range(1, n_cycles + 1)]


def ttd_from_pfs(pfs_curve: List[float], ae_discontinuation_total: float, other_discontinuation_total: float = 0.0) -> List[float]:
    """TTD ≈ PFS × (1 − накопленные отмены не из-за прогрессии). Отмены равномерно по циклам (допущение).
    Не использовать, если кривая TTD уже взята из публикации — будет двойной счёт."""
    n = len(pfs_curve)
    tot = min(1.0, ae_discontinuation_total + other_discontinuation_total)
    return [s * (1 - tot * k / n) for k, s in enumerate(pfs_curve)]


def ae_discontinuation_total(r: RegimenCostParams) -> float:
    return min(1.0, sum(a.discontinuation_rate for a in r.adverse_events))


def _base_curve(r: RegimenCostParams) -> Tuple[List[float], str]:
    if r.survival_curve:
        curve, src = list(r.survival_curve), f"{r.curve_type}: задана S(k)"
    else:
        n = max(1, round((r.mpfs_months or 6.0) * DAYS_PER_MONTH / r.cycle_length_days))
        curve, src = [1.0] * n, "оценка: MPFS_RECT — быстрая оценка по mPFS (все на терапии до медианы), см. quick_range"
    if r.fixed_max_cycles is not None:
        curve = curve[: r.fixed_max_cycles]
    return curve, src


def quick_estimate_range(r: RegimenCostParams, mpfs_months: Optional[float] = None,
                         short_mult: float = 0.7, long_mult: float = 1.3) -> Dict[str, Any]:
    """Быстрая оценка «месячная стоимость × mPFS» с диапазоном короткий/базовый/длинный курс (п.2.2 руководства)."""
    m = mpfs_months or r.mpfs_months or 6.0
    monthly = (calc_packs_per_cycle(r) * calc_payer_price(r) + r.admin_monitoring_per_cycle_rub) * DAYS_PER_MONTH / r.cycle_length_days
    cap = r.fixed_max_cycles * r.cycle_length_days / DAYS_PER_MONTH if r.fixed_max_cycles else None
    out = {"data_tag": "оценка", "monthly_cost_rub": round(monthly, 2)}
    for name, mult in (("short", short_mult), ("base", 1.0), ("long", long_mult)):
        months = min(m * mult, cap) if cap else m * mult
        out[name] = {"months": round(months, 2), "cost_per_patient_rub": round(monthly * months + _one_off(r), 2)}
    return out


def _truncate_to_horizon(curve, cycle_days, horizon_years):
    if horizon_years is None:
        return curve
    n = horizon_years * DAYS_PER_YEAR / cycle_days
    return [s * min(1.0, n - k) for k, s in enumerate(curve) if k < n]


def _patient_cycles_per_month(curve: List[float], cycle_days: int, n_months: int) -> List[float]:
    cpm = DAYS_PER_MONTH / cycle_days
    out = []
    for j in range(n_months):
        a, b = j * cpm, (j + 1) * cpm
        tot = 0.0
        for k in range(int(a), min(len(curve), math.ceil(b))):
            lo, hi = max(a, k), min(b, k + 1)
            if hi > lo:
                tot += (hi - lo) * curve[k]
        out.append(tot)
    return out


def _monthly_starts(y_starts, first_month, weights):
    if weights and len(weights) == 12:
        raw = [w if (i + 1) >= first_month else 0.0 for i, w in enumerate(weights)]
        s = sum(raw) or 1.0
        return [y_starts * w / s for w in raw]
    active = 12 - first_month + 1
    return [y_starts / active if m >= first_month else 0.0 for m in range(1, 13)]


def _idx(lst: Optional[List[float]], i: int) -> float:
    return 1.0 if not lst else lst[min(i, len(lst) - 1)]


def generic_price_path(years: int, entry_year_index: int, drop: float = 0.5) -> List[float]:
    """Индекс цены по годам: с года entry_year_index (1-based) цена падает на drop (выход дженериков), п.7. ДОПУЩЕНИЕ."""
    return [1.0 if y + 1 < entry_year_index else 1.0 - drop for y in range(years)]


# ───────────────────────── Блок 2: календарь ─────────────────────────
def calc_cycles_and_calendar(
    starts_per_year: float, r: RegimenCostParams, launch_month: int = 1,
    monthly_starts_weights: Optional[List[float]] = None, years: int = 1, annual_growth: float = 0.0,
    uptake: Optional[List[float]] = None, price_index_by_year: Optional[List[float]] = None,
    starts_by_year: Optional[List[float]] = None, trace=None,
) -> Dict[str, Any]:
    """uptake — множители 0..1 по месяцам с запуска (кривая внедрения); price_index_by_year — индекс цены по годам;
    starts_by_year — явные годовые старты (поток + выборка контингента), иначе starts_per_year×(1+g)^(y−1)."""
    if not (1 <= launch_month <= 12):
        raise ValueError("launch_month должен быть от 1 до 12")
    if years < 1:
        raise ValueError("years >= 1")
    if not math.isfinite(starts_per_year) or starts_per_year < 0:
        raise ValueError("starts_per_year должен быть конечным и >= 0")
    if uptake is not None and (not uptake or any(not math.isfinite(u) or not (0 <= u <= 1) for u in uptake)):
        raise ValueError("uptake должен быть непустым списком значений 0..1")
    if monthly_starts_weights is not None and (
        len(monthly_starts_weights) != 12 or any(not math.isfinite(w) or w < 0 for w in monthly_starts_weights)
    ):
        raise ValueError("monthly_starts_weights должен содержать 12 неотрицательных конечных весов")
    if starts_by_year is not None and (
        len(starts_by_year) < years or any(not math.isfinite(s) or s < 0 for s in starts_by_year[:years])
    ):
        raise ValueError("starts_by_year должен содержать не менее years неотрицательных конечных значений")
    if not math.isfinite(annual_growth) or annual_growth <= -1:
        raise ValueError("annual_growth должен быть конечным и больше -1")
    if price_index_by_year is not None and (
        not price_index_by_year or any(not math.isfinite(x) or x < 0 for x in price_index_by_year)
    ):
        raise ValueError("price_index_by_year должен содержать неотрицательные конечные значения")

    curve, curve_src = _base_curve(r)
    ppc = calc_packs_per_cycle(r)
    net, pay = calc_net_price(r), calc_payer_price(r)
    one_off = _one_off(r)
    M = 12 * years

    starts: List[float] = []
    for y in range(years):
        ys = starts_by_year[min(y, len(starts_by_year) - 1)] if starts_by_year else starts_per_year * (1 + annual_growth) ** y
        starts += _monthly_starts(ys, launch_month if y == 0 else 1, monthly_starts_weights)
    if uptake:
        for g in range(M):
            off = g - (launch_month - 1)
            if off >= 0:
                starts[g] *= uptake[min(off, len(uptake) - 1)]

    cyc = _patient_cycles_per_month(curve, r.cycle_length_days, M)
    cpm = DAYS_PER_MONTH / r.cycle_length_days
    monthly, yearly, acc = [], [], None
    for m in range(M):
        pc = tail_pc = 0.0
        for tau in range(m + 1):
            j = m - tau
            if j < len(cyc):
                v = starts[tau] * cyc[j]
                pc += v
                if tau // 12 < m // 12:
                    tail_pc += v
        head = sum(starts[tau] * curve[int((m - tau) * cpm)] for tau in range(m + 1) if int((m - tau) * cpm) < len(curve))
        packs = pc * ppc
        pi = _idx(price_index_by_year, m // 12)
        if m < 12:
            monthly.append({"month": m + 1, "new_starts": round(starts[m], 2), "active_patients": round(head, 2),
                            "packs": round(packs, 1), "company_revenue_rub": round(packs * net * pi, 2),
                            "payer_drug_cost_rub": round(packs * pay * pi, 2)})
        if m % 12 == 0:
            acc = dict(starts=0.0, pc=0.0, tail=0.0, packs=0.0, rev=0.0, drug=0.0)
        acc["starts"] += starts[m]; acc["pc"] += pc; acc["tail"] += tail_pc; acc["packs"] += packs
        acc["rev"] += packs * net * pi; acc["drug"] += packs * pay * pi
        if m % 12 == 11:
            yearly.append({
                "year_index": m // 12 + 1, "starts": round(acc["starts"], 1), "patient_cycles": round(acc["pc"], 1),
                "packs": round(acc["packs"], 1),
                "tail_share_of_cycles": round(acc["tail"] / acc["pc"], 4) if acc["pc"] > 0 else 0.0,
                "price_index": _idx(price_index_by_year, m // 12),
                "company_revenue_rub": round(acc["rev"], 2),
                "payer_budget_rub": round(acc["drug"] + acc["pc"] * r.admin_monitoring_per_cycle_rub + acc["starts"] * one_off, 2),
            })
    ltv = sum(s * ppc * net for s in curve)
    y1 = yearly[0]
    peak = max(yearly, key=lambda y: y["company_revenue_rub"])
    out = {
        "packs_per_cycle": round(ppc, 4) if isinstance(ppc, float) else ppc,
        "net_price_rub": net, "payer_price_rub": pay, "curve_source": curve_src, "cycles_in_course": len(curve),
        "starts_in_launch_year": y1["starts"], "patient_cycles_year": y1["patient_cycles"],
        "packs_year": round(y1["packs"]), "company_revenue_year_rub": y1["company_revenue_rub"],
        "payer_budget_year_rub": y1["payer_budget_rub"],
        "peak_year_index": peak["year_index"], "peak_company_revenue_rub": peak["company_revenue_rub"],
        "ltv_per_patient_rub": round(ltv, 2),
        "payer_total_per_patient_rub": round(calc_course_cost_per_patient(r)["total_rub"], 2),
        "years": yearly, "monthly_breakdown": monthly, "data_tag": "оценка",
    }
    if curve_src.startswith("оценка"):
        out["quick_range"] = quick_estimate_range(r)
    if trace:
        trace.add(f"Календарь «{r.name}»", "N_k=N_старты×S(k); пациенто-циклы→упаковки×P_net",
                  {"packs_per_cycle": ppc, "net_price": net, "curve": curve_src, "uptake": bool(uptake),
                   "price_index": price_index_by_year}, {"year1_revenue": y1["company_revenue_rub"], "peak": peak["company_revenue_rub"]})
    return out


def calc_course_cost_per_patient(r: RegimenCostParams, horizon_years: Optional[float] = None) -> Dict[str, float]:
    """Затраты плательщика НА ТЕРАПИИ (без последующих линий — см. pharmacoecon.evaluate_arm)."""
    curve, _ = _base_curve(r)
    curve = _truncate_to_horizon(curve, r.cycle_length_days, horizon_years)
    ppc, pay = calc_packs_per_cycle(r), calc_payer_price(r)
    drug = sum(s * ppc * pay for s in curve)
    admin = sum(s * r.admin_monitoring_per_cycle_rub for s in curve)
    other = _one_off(r)
    return {"drug_rub": drug, "admin_rub": admin, "other_rub": other, "total_rub": drug + admin + other}


# ───────────────────────── Блок 4 ─────────────────────────
def calc_cer_icer(new_cost_per_patient, new_eff: EfficacyParams, comp_cost_per_patient, comp_eff: EfficacyParams,
                  gdp_per_capita_rub: float = 1_350_000.0, trace=None, wtp_multiplier: Optional[float] = None) -> Dict[str, Any]:
    if new_eff.effect_unit != comp_eff.effect_unit:
        raise ValueError("Единицы эффекта должны совпадать")
    if abs(new_eff.horizon_years - comp_eff.horizon_years) > EPS:
        raise ValueError("Временной горизонт сравнения должен совпадать")
    cer_new = new_cost_per_patient / new_eff.effect_value if new_eff.effect_value > 0 else None
    cer_comp = comp_cost_per_patient / comp_eff.effect_value if comp_eff.effect_value > 0 else None
    dC = new_cost_per_patient - comp_cost_per_patient
    dE = new_eff.effect_value - comp_eff.effect_value
    thr = wtp_multiplier * gdp_per_capita_rub if new_eff.effect_unit == "QALY" and wtp_multiplier is not None else None
    icer, status, within = None, "", None
    if abs(dE) < EPS:
        status = "Нулевая разница эффектов — выводится только ΔC"
    else:
        icer = dC / dE
        if dE > 0 and dC <= 0:
            status, within = "dominant: эффективнее и не дороже", True
        elif dE < 0 and dC >= 0:
            status, within = "dominated: менее эффективно и не дешевле", False
        elif dE > 0:
            status, within = "OK", ((icer <= thr) if thr is not None else None)
        else:
            status, within = "cheaper_less_effective: требуется экспертная оценка", None
    if trace:
        trace.add("ICER", "(C_нов−C_сравн)/(E_нов−E_сравн)", {"C_new": new_cost_per_patient, "C_comp": comp_cost_per_patient,
                  "E_new": new_eff.effect_value, "E_comp": comp_eff.effect_value}, icer)
    return {"effect_unit": new_eff.effect_unit, "horizon_years": new_eff.horizon_years,
            "cer_new_rub": round(cer_new, 2) if cer_new is not None else None,
            "cer_comp_rub": round(cer_comp, 2) if cer_comp is not None else None,
            "delta_cost_rub": round(dC, 2), "delta_effect": round(dE, 4),
            "icer_rub": round(icer, 2) if icer is not None else None, "icer_note": status,
            "wtp_multiplier": wtp_multiplier, "wtp_threshold_rub_per_qaly": round(thr, 2) if thr else None,
            "wtp_threshold_3x_gdp_rub": round(thr, 2) if thr else None, "within_3x_gdp_threshold": within}


def calc_max_price_at_wtp(r, new_eff, comp_cost, comp_eff, gdp_per_capita_rub, wtp_multiplier: Optional[float] = None) -> Optional[float]:
    if wtp_multiplier is None:
        return None
    dE = new_eff.effect_value - comp_eff.effect_value
    if new_eff.effect_unit != "QALY" or dE <= EPS:
        return None
    a = calc_course_cost_per_patient(replace(r, contract_price_rub=0.0), new_eff.horizon_years)["total_rub"]
    b = calc_course_cost_per_patient(replace(r, contract_price_rub=1.0), new_eff.horizon_years)["total_rub"] - a
    if b <= 0:
        return None
    return round(max(0.0, (wtp_multiplier * gdp_per_capita_rub * dE + comp_cost - a) / b), 2)


def blend_comparators(arms: List[ComparatorArm], horizon_years: float, price_index: float = 1.0) -> Tuple[float, EfficacyParams]:
    """Средневзвешенные затраты и эффект смеси сравнения (веса = доли назначений)."""
    if not arms:
        raise ValueError("нужна хотя бы одна схема сравнения")
    w = sum(a.weight for a in arms)
    if abs(w - 1.0) > 1e-6:
        raise ValueError(f"веса схем сравнения должны давать 1, получено {w}")
    units = {a.efficacy.effect_unit for a in arms}
    hz = {a.efficacy.horizon_years for a in arms}
    if len(units) > 1 or len(hz) > 1:
        raise ValueError("единицы эффекта и горизонт схем сравнения должны совпадать")
    cost = sum(a.weight * calc_course_cost_per_patient(
        replace(a.regimen, contract_price_rub=a.regimen.contract_price_rub * price_index), horizon_years)["total_rub"] for a in arms)
    eff = sum(a.weight * a.efficacy.effect_value for a in arms)
    return cost, EfficacyParams(eff, arms[0].efficacy.effect_unit, arms[0].efficacy.horizon_years)


# ───────────────────────── Сценарии, диапазоны, чувствительность ─────────────────────────
def _apply(cohort, regimen, name, v):
    if hasattr(cohort, name):
        return replace(cohort, **{name: v}), regimen
    if hasattr(regimen, name):
        return cohort, replace(regimen, **{name: v})
    raise KeyError(f"Неизвестный параметр {name}")


def build_scenarios_from_ranges(ranges: Dict[str, ParamRange]) -> Dict[str, Dict[str, float]]:
    """low = пессимистичная граница по каждому параметру, high = оптимистичная (по полю better)."""
    out = {"low": {}, "base": {}, "high": {}}
    for n, r in ranges.items():
        pess, opt = (r.low, r.high) if r.better == "high" else (r.high, r.low)
        out["low"][n], out["base"][n], out["high"][n] = pess, r.base, opt
    return out


def _run_one(cohort, regimen, new_eff, comp_arms: List[ComparatorArm], launch_month, gdp, years,
             uptake=None, cand_price_idx=None, comp_price_idx=None, trace=None, wtp_multiplier: float = 3.0) -> Dict[str, Any]:
    funnel = calc_patient_funnel(cohort, trace)
    flow, growth = funnel["expected_starts_exact"], funnel["growth_used"]
    depl = cohort.stock_depletion_years
    starts_by_year = [flow * (1 + growth) ** y + (funnel["stock_starts_exact"] / depl if y < depl else 0.0) for y in range(years)]
    econ = calc_cycles_and_calendar(0.0, regimen, launch_month, years=years, uptake=uptake,
                                    price_index_by_year=cand_price_idx, starts_by_year=starts_by_year, trace=trace)
    comp_econs = [calc_cycles_and_calendar(0.0, a.regimen, launch_month, years=years, uptake=uptake,
                                           price_index_by_year=comp_price_idx, starts_by_year=starts_by_year) for a in comp_arms]
    comp_budget = [sum(a.weight * e["years"][y]["payer_budget_rub"] for a, e in zip(comp_arms, comp_econs)) for y in range(years)]

    hz = new_eff.horizon_years
    comp_cost, comp_eff = blend_comparators(comp_arms, hz)
    new_cost = calc_course_cost_per_patient(regimen, hz)["total_rub"]
    cea = calc_cer_icer(new_cost, new_eff, comp_cost, comp_eff, gdp, trace, wtp_multiplier)
    cea["max_contract_price_at_3x_gdp_rub"] = calc_max_price_at_wtp(regimen, new_eff, comp_cost, comp_eff, gdp, wtp_multiplier)

    icer_by_year = []   # п.7: ICER при изменении цен по годам (напр. выход дженериков у сравнения)
    for y in range(years):
        c_new = calc_course_cost_per_patient(replace(regimen, contract_price_rub=regimen.contract_price_rub * _idx(cand_price_idx, y)), hz)["total_rub"]
        c_cmp, e_cmp = blend_comparators(comp_arms, hz, _idx(comp_price_idx, y))
        c = calc_cer_icer(c_new, new_eff, c_cmp, e_cmp, gdp, None, wtp_multiplier)
        icer_by_year.append({"year_index": y + 1, "icer_rub": c["icer_rub"], "within_3x_gdp_threshold": c["within_3x_gdp_threshold"]})

    bia = [round(econ["years"][y]["payer_budget_rub"] - comp_budget[y], 2) for y in range(years)]
    return {"funnel": funnel, "economics": econ, "budget_impact_delta_rub": bia[0], "budget_impact_by_year_rub": bia,
            "comparator_budget_by_year_rub": [round(x, 2) for x in comp_budget], "cea": cea, "icer_by_year": icer_by_year}


def _arms(comp_regimen, comp_eff, comp_arms):
    if comp_arms:
        return comp_arms
    if comp_regimen is None or comp_eff is None:
        raise ValueError("задайте comp_regimen+comp_eff или comp_arms")
    return [ComparatorArm(comp_regimen, comp_eff, 1.0)]


def _run_scenarios(overrides: Dict[str, Dict[str, float]], base_cohort, base_regimen, new_eff, arms, launch_month, gdp, years,
                   uptake, cand_idx, comp_idx, wtp_multiplier=3.0) -> Dict[str, Dict[str, Any]]:
    out = {}
    for name, ov in overrides.items():
        c, r = base_cohort, base_regimen
        for k, v in ov.items():
            c, r = _apply(c, r, k, v)
        res = _run_one(c, r, new_eff, arms, launch_month, gdp, years, uptake, cand_idx, comp_idx, None, wtp_multiplier)
        res["scenario_inputs"] = {**ov, "data_tag": "оценка"}
        out[name] = res
    return out


def run_three_scenarios(base_cohort, base_regimen, new_eff, comp_regimen=None, comp_eff=None,
                        launch_month: int = 1, gdp_per_capita_rub: float = 1_350_000.0, years: int = 5,
                        multipliers: Optional[Dict[str, Dict[str, float]]] = None,
                        comp_arms: Optional[List[ComparatorArm]] = None, uptake=None,
                        cand_price_index=None, comp_price_index=None,
                        ranges: Optional[Dict[str, ParamRange]] = None, wtp_multiplier: float = 3.0) -> Dict[str, Dict[str, Any]]:
    """Сценарии low/base/high. Если заданы ranges (п.15) — границы из диапазонов; иначе множители (устаревший способ)."""
    arms = _arms(comp_regimen, comp_eff, comp_arms)
    if ranges:
        ov = build_scenarios_from_ranges(ranges)
    else:
        ov = {}
        for n, m in (multipliers or SCENARIO_MULTIPLIERS).items():
            ov[n] = {"market_share": min(1.0, base_cohort.market_share * m["share_mult"]),
                     "therapy_access": min(1.0, base_cohort.therapy_access * m["access_mult"]),
                     "contract_price_rub": round(base_regimen.contract_price_rub * m["price_mult"], 2)}
    return _run_scenarios(ov, base_cohort, base_regimen, new_eff, arms, launch_month, gdp_per_capita_rub, years,
                          uptake, cand_price_index, comp_price_index, wtp_multiplier)


def run_sensitivity(cohort, regimen, new_eff, comp_regimen=None, comp_eff=None, launch_month=1,
                    gdp_per_capita_rub=1_350_000.0, years=5, delta=0.20, comp_arms=None, uptake=None,
                    ranges: Optional[Dict[str, ParamRange]] = None, wtp_multiplier: float = 3.0) -> List[Dict[str, Any]]:
    """Торнадо. С ranges — границы из источников; иначе ±delta."""
    arms = _arms(comp_regimen, comp_eff, comp_arms)

    def run(c, r):
        x = _run_one(c, r, new_eff, arms, launch_month, gdp_per_capita_rub, years, uptake, None, None, None, wtp_multiplier)
        return x["economics"]["peak_company_revenue_rub"], x["cea"]["icer_rub"]

    if ranges:
        specs = [(n, rg.low, rg.high) for n, rg in ranges.items()]
    else:
        specs = []
        for n in ("contract_price_rub", "market_share", "therapy_access", "test_coverage", "mutation_rate", "clinical_eligibility"):
            b = getattr(regimen if n == "contract_price_rub" else cohort, n)
            specs.append((n, b * (1 - delta), min(1.0, b * (1 + delta)) if n != "contract_price_rub" else b * (1 + delta)))
    rows = []
    for n, lo, hi in specs:
        c1, r1 = _apply(cohort, regimen, n, lo); c2, r2 = _apply(cohort, regimen, n, hi)
        (rl, il), (rh, ih) = run(c1, r1), run(c2, r2)
        rows.append({"parameter": n, "low_value": round(lo, 4), "high_value": round(hi, 4),
                     "peak_revenue_low_rub": rl, "peak_revenue_high_rub": rh, "icer_low_rub": il, "icer_high_rub": ih,
                     "revenue_swing_rub": round(abs(rh - rl), 2), "data_tag": "оценка"})
    return sorted(rows, key=lambda x: -x["revenue_swing_rub"])


def describe_assumptions(cohort, regimen, comp) -> List[Dict[str, Any]]:
    rows = []
    for k in ("cohort_total", "stock_cohort_total", "test_coverage", "mutation_rate", "vus_rate", "clinical_eligibility", "therapy_access", "market_share"):
        rows.append({"name": k, "value": getattr(cohort, k), "data_tag": "оценка", "source": None, "as_of": None})
    for rg, tag in ((regimen, "candidate"), (comp, "comparator")):
        for k in ("contract_price_rub", "auction_discount", "vat_rate", "distributor_margin", "dose_per_cycle_mg",
                  "relative_dose_intensity", "cycle_length_days", "curve_type"):
            rows.append({"name": f"{tag}.{k}", "value": getattr(rg, k), "data_tag": "оценка", "source": None, "as_of": None})
    return rows
