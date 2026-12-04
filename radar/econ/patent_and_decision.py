"""
patent_and_decision.py  (v2)
Патентный статус, производственная реализуемость и детерминированное бизнес-решение для досье.
Пять допустимых решений: Собственная разработка | Лицензирование | Производство | Наблюдать | Снизить приоритет.
"""
from __future__ import annotations
import datetime
import math
from dataclasses import dataclass
from typing import Optional, Literal, Dict, List, Any


@dataclass
class PatentAssessment:
    molecule_code: str
    inn_or_name: str
    primary_patent_number: Optional[str]
    primary_patent_expiry_year: Optional[int]      # с учётом SPC
    secondary_patents_blocking: bool
    data_exclusivity_until_year: Optional[int]     # 6 лет (4+2) защиты данных в РФ
    fto_risk: Literal["LOW", "MEDIUM", "HIGH"]
    licensor_willing_to_partner: bool
    compulsory_license_applicable: bool            # ст. 1360/1362 ГК РФ
    notes: str = ""


@dataclass
class ManufacturingAssessment:
    product_type: Literal["small_molecule", "biologic", "cell_therapy", "radiopharma"]
    api_synthesis_feasible_rf: bool
    finished_form_feasible_rf: bool
    tech_transfer_months: int
    capex_level: Literal["LOW", "MEDIUM", "HIGH"]
    cold_chain_or_isotope_logistics: bool
    intermediates_supply_risk: Literal["LOW", "MEDIUM", "HIGH"]
    notes: str = ""


PHASE_RANK = {"EARLY_PHASE1": 0, "PHASE1": 1, "PHASE2": 2, "PHASE3": 3, "FILED": 4, "APPROVED": 5}
# Годы до подачи досье в ЕАЭС по стадии — ОЦЕНОЧНЫЙ ориентир (допущение, редактируется)
YEARS_TO_FILING = {0: 8.0, 1: 7.0, 2: 4.0, 3: 1.0, 4: 0.0, 5: 0.0}


def parse_phase(phase: str) -> Dict[str, Any]:
    """'PHASE1/PHASE2' (совмещённая) → ранг = максимальная фаза, combined=True; неизвестное → rank None."""
    tokens = [t.strip().upper().replace(" ", "") for t in phase.replace("|", "/").split("/") if t.strip()]
    ranks = [PHASE_RANK[t] for t in tokens if t in PHASE_RANK]
    return {"raw": phase, "rank": max(ranks) if ranks else None,
            "combined": len(tokens) > 1, "unknown": len(ranks) != len(tokens)}


_ROUTE_OF_ACTION = {"Собственная": "own", "Лицензирование": "license", "Производство": "manufacture"}


def _econ_sentence(e: Optional[Dict[str, Any]]) -> str:
    if not e:
        return ""
    parts = []
    if e.get("peak_revenue_rub") is not None:
        parts.append(f"пиковая выручка ≈ {e['peak_revenue_rub'] / 1e6:.1f} млн ₽/год")
    if e.get("icer_rub") is not None:
        parts.append(f"ICER ≈ {e['icer_rub'] / 1e6:.2f} млн ₽/QALY ({e.get('icer_status', '')})")
    return " Экономика: " + "; ".join(parts) + "." if parts else ""


def evaluate_business_hypothesis(
    patent: PatentAssessment,
    mfg: ManufacturingAssessment,
    launch_year: int,
    base_annual_revenue_rub: float,
    within_3x_gdp_threshold: Optional[bool],
    phase: str,
    *,
    clinical_failure: bool = False,
    economics: Optional[Dict[str, Any]] = None,   # peak_revenue_rub, icer_rub, icer_status, max_price_rub
    in_zhnvlp: Optional[bool] = None,
    in_clinical_guidelines: Optional[bool] = None,
    eaeu_registration_months: int = 12,
    current_year: Optional[int] = None,
    enforce_launch_feasibility: bool = False,
    valuations: Optional[Dict[str, Dict[str, Any]]] = None,   # rNPV по маршрутам own/license/manufacture
    years_to_filing: Optional[Dict[int, float]] = None,       # лет до подачи по стадии (по терапевтической области)
    low_revenue_threshold_rub: float = 15_000_000,            # используется ТОЛЬКО без valuations (допущение)
) -> Dict[str, Any]:
    """
    base_annual_revenue_rub — передавайте ПИКОВУЮ годовую выручку, а не выручку неполного года запуска.
    Новое: реалистичность года запуска по фазе, совмещённые фазы, клинический провал, ЖНВЛП/КР в пробелах данных.
    """
    now = current_year or datetime.date.today().year
    ph = parse_phase(phase)
    warnings: List[str] = []
    data_gaps: List[str] = []

    earliest = None
    if ph["rank"] is not None:
        earliest = now + math.ceil((years_to_filing or YEARS_TO_FILING)[ph["rank"]] + eaeu_registration_months / 12)
        if launch_year < earliest:
            warnings.append(f"Год запуска {launch_year} нереалистичен для стадии {phase}: "
                            f"раньше ≈{earliest} г. (оценка, регистрация в ЕАЭС {eaeu_registration_months} мес.).")
    else:
        data_gaps.append(f"Неизвестная стадия «{phase}» — реалистичность года запуска не проверена.")
    if ph["combined"]:
        warnings.append("Совмещённая фаза: эффективность в целевой когорте интерпретировать осторожно.")
    if in_zhnvlp is None:
        data_gaps.append("Не указан статус ЖНВЛП (влияет на госзакупки и предельную цену).")
    elif not in_zhnvlp:
        warnings.append("Нет в ЖНВЛП: госзакупки ограничены.")
    if in_clinical_guidelines is None:
        data_gaps.append("Не указано включение в клинические рекомендации/КСГ.")
    elif not in_clinical_guidelines:
        warnings.append("Нет в клинических рекомендациях: регистрация сама по себе продаж не гарантирует.")

    eff_launch = max(launch_year, earliest) if (enforce_launch_feasibility and earliest) else launch_year
    patent_clear_year = max(patent.primary_patent_expiry_year or 0, patent.data_exclusivity_until_year or 0)
    # консервативно: если охрана истекает в год запуска, считаем окно ещё закрытым (>=)
    blocked = (patent_clear_year >= eff_launch) or patent.secondary_patents_blocking
    econ_txt = _econ_sentence(economics)
    max_price = (economics or {}).get("max_price_rub")
    rev_mln = round(base_annual_revenue_rub * 0.25 / 1e6, 1)

    if clinical_failure:
        action = "Снизить приоритет"
        reason = "Клиническая неудача/остановка исследования в целевой когорте." + econ_txt
        risk = "Клинический: эффективность не подтверждена."
        trigger = "Новые положительные данные КИ в целевой когорте."
    elif valuations is None and base_annual_revenue_rub < low_revenue_threshold_rub and within_3x_gdp_threshold is False:
        action = "Снизить приоритет"
        reason = "Низкий потенциал (<15 млн ₽/год, оценка) и превышение порога 3× ВВП на QALY." + econ_txt
        risk = "Низкая окупаемость при высокой цене терапии для бюджета ОМС."
        trigger = (f"Снижение контрактной цены до ≤{max_price:,.0f} ₽/уп. (порог ICER=3×ВВП) или рост когорты ≥2×."
                   if max_price else "Снижение цены на ≥30% или расширение когорты в 2 раза.")
    elif ph["rank"] is not None and ph["rank"] <= 1:
        action = "Наблюдать"
        reason = "Кандидат на I фазе КИ; эффективность в целевой когорте не подтверждена." + econ_txt
        risk = "Высокий риск провала при переходе во II фазу или устаревания на фоне лидеров III фазы."
        trigger = f"Публикация промежуточных данных ORR/mPFS II фазы (ориентир — {launch_year - 2} г.)."
    elif blocked:
        if patent.licensor_willing_to_partner:
            can_localize = mfg.finished_form_feasible_rf or mfg.api_synthesis_feasible_rf
            action = "Лицензирование + локализация производства" if can_localize else "Лицензирование"
            reason = (f"Патент/эксклюзивность действуют до {patent_clear_year} г.; правообладатель открыт к партнёрству"
                      + ("; площадка позволяет локализовать выпуск («третий лишний»)." if can_localize
                         else "; оптимальный вход — лицензия на РФ/ЕАЭС.") + econ_txt)
            risk = "Затягивание переговоров по роялти/трансферу и сдвиг регистрации ЕАЭС."
            trigger = (f"Отказ правообладателя от сделки или цена трансфера выше {rev_mln} млн ₽ "
                       "(25% пиковой годовой выручки — допущение).")
        elif mfg.finished_form_feasible_rf and mfg.capex_level != "HIGH":
            action = "Производство (контрактное для правообладателя / под принудительную лицензию)"
            reason = "Рынок РФ закрыт охраной, но есть готовая площадка для контрактного выпуска." + econ_txt
            risk = (f"Патентный риск FTO={patent.fto_risk}: собственный запуск до {patent_clear_year} г. "
                    "возможен только по лицензии/принудительной лицензии.")
            trigger = (f"Истечение охраны в {patent_clear_year} г."
                       + (" или решение о принудительном лицензировании (ст. 1360/1362 ГК РФ)."
                          if patent.compulsory_license_applicable else "."))
        else:
            action = "Наблюдать"
            reason = f"Рынок закрыт патентом/эксклюзивностью до {patent_clear_year} г., лицензия недоступна." + econ_txt
            risk = "Коммерческий запуск невозможен до окончания охраны."
            trigger = f"Приближение истечения охраны ({patent_clear_year - 2} г.) для старта воспроизведённого препарата."
    else:
        full = mfg.api_synthesis_feasible_rf and mfg.finished_form_feasible_rf
        action = "Собственная разработка (полный цикл: АФС + ГЛФ)" if full else "Собственная разработка (готовая форма)"
        reason = ("Патентное окно открыто" + ("; собственная АФС и ГЛФ дают преференции на госторгах." if full
                  else "; выпуск ГЛФ на своей площадке.") + econ_txt)
        risk = ("Зависимость от импортных интермедиатов и выход дженериков конкурентов."
                if mfg.intermediates_supply_risk != "LOW"
                else "Появление более эффективных конкурентов из III фазы к году запуска.")
        trigger = f"Падение цены референта >20% или сдвиг регистрации за {launch_year + 1} г."

    if within_3x_gdp_threshold is False and action not in ("Снизить приоритет",):
        warnings.append("ICER выше порога готовности платить: высокий риск отказа в финансировании/давления на цену"
                        + (f" (ориентир цены ≤ {max_price:,.0f} ₽/уп.)." if max_price else "."))
    gate = None
    route = next((v for k, v in _ROUTE_OF_ACTION.items() if action.startswith(k)), None)
    if valuations is None:
        warnings.append(f"Порог низкого потенциала {low_revenue_threshold_rub / 1e6:.0f} млн ₽/год — допущение; задайте valuations (rNPV).")
    elif route and route in valuations:
        v = valuations[route]
        best = max(valuations.items(), key=lambda kv: kv[1]["rnpv_rub"])
        gate = {"route": route, "rnpv_rub": v["rnpv_rub"], "npv_unrisked_rub": v["npv_unrisked_rub"],
                "breakeven_revenue_multiplier": v["breakeven_revenue_multiplier"],
                "min_peak_revenue_rub": v["min_peak_revenue_for_rnpv_zero_rub"], "best_route": best[0],
                "best_route_rnpv_rub": best[1]["rnpv_rub"]}
        if v["rnpv_rub"] < 0:
            mult = v["breakeven_revenue_multiplier"]
            hopeless = mult is None or mult > 3 or within_3x_gdp_threshold is False
            action = "Снизить приоритет" if hopeless else "Наблюдать"
            reason = (f"rNPV маршрута «{route}» = {v['rnpv_rub'] / 1e6:.1f} млн ₽ < 0 (PoS {v['pos_to_approval']:.0%}, оценка)."
                      + (f" Безубыточность требует выручки ×{mult:.1f} от модельной." if mult else " Безубыточность недостижима при разумной выручке.")
                      + econ_txt)
            risk = "Экономический: затраты компании не окупаются при текущей выручке."
            parts = []
            if v["min_peak_revenue_for_rnpv_zero_rub"]:
                parts.append(f"пиковая выручка ≥ {v['min_peak_revenue_for_rnpv_zero_rub'] / 1e6:.0f} млн ₽/год")
            if max_price:
                parts.append(f"цена ≤ {max_price:,.0f} ₽/уп. (порог ICER)")
            if best[1]["rnpv_rub"] > 0:
                parts.append(f"переход на маршрут «{best[0]}» (rNPV > 0)")
            trigger = "Пересмотр при: " + "; ".join(parts) + "." if parts else "Пересмотр при изменении затрат/выручки."

    return {
        "molecule_code": patent.molecule_code,
        "recommended_action": action,
        "primary_rationale": reason,
        "key_risk": risk,
        "review_trigger": trigger,
        "patent_clear_year": patent_clear_year,
        "launch_year_used": eff_launch,
        "earliest_feasible_launch_year": earliest,
        "fto_risk": patent.fto_risk,
        "manufacturing_capex": mfg.capex_level,
        "economic_gate": gate,
        "warnings": warnings,
        "data_gaps": data_gaps,
    }
