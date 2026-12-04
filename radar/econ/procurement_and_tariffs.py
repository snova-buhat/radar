"""
procurement_and_tariffs.py  (v2)
Выгрузки госзакупок («Курсор.Контракты + Отгрузки», ЕИС) и тарифы ОМС/ВМП (Пост. № 2188).
Контракты и отгрузки — раздельно. Каждый показатель: источник, период, знаменатель, тип данных.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import List, Dict, Optional, Any
import pandas as pd


@dataclass
class ProcurementRecord:
    record_type: str          # "contract" | "shipment"
    inn: str
    trade_name: str
    dosage_form: str
    strength_mg: float
    pack_size: int
    manufacturer: str
    supplier: str
    buyer: str
    region: str
    event_date: str           # ISO YYYY-MM-DD
    packs_qty: int
    total_sum_rub: float
    source_name: str
    source_url: str


_DEDUP_KEYS = ["record_type", "inn", "trade_name", "strength_mg", "pack_size", "supplier", "buyer",
               "event_date", "packs_qty", "total_sum_rub"]


def _prepare(records, target_inn, date_from, date_to, region, dedupe):
    if not target_inn or not target_inn.strip():
        raise ValueError("target_inn обязателен")
    if date_from and date_to and pd.Timestamp(date_from) > pd.Timestamp(date_to):
        raise ValueError("date_from не может быть позже date_to")
    df = pd.DataFrame([r.__dict__ for r in records])
    issues: List[str] = []
    if df.empty:
        return df, issues, 0
    required = set(ProcurementRecord.__dataclass_fields__)
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"В записях отсутствуют поля: {', '.join(sorted(missing))}")
    df["inn"] = df["inn"].fillna("").astype(str)
    for col in ("packs_qty", "total_sum_rub", "strength_mg", "pack_size"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    invalid_numeric = df[["packs_qty", "total_sum_rub", "strength_mg", "pack_size"]].isna().any(axis=1)
    if invalid_numeric.any():
        issues.append(f"{int(invalid_numeric.sum())} записей с некорректными числовыми полями исключены")
        df = df[~invalid_numeric].copy()
    df = df[df["inn"].str.strip().str.lower() == target_inn.strip().lower()].copy()
    df["event_date"] = pd.to_datetime(df["event_date"], errors="coerce")
    bad_dates = int(df["event_date"].isna().sum())
    if bad_dates:
        issues.append(f"{bad_dates} записей с нераспознанной датой исключены")
        df = df[df["event_date"].notna()]
    if date_from:
        df = df[df["event_date"] >= pd.Timestamp(date_from)]
    if date_to:
        df = df[df["event_date"] <= pd.Timestamp(date_to)]
    if region:
        df = df[df["region"] == region]
    bad = df[(df["packs_qty"] <= 0) | (df["total_sum_rub"] <= 0)]
    if len(bad):
        issues.append(f"{len(bad)} записей с нулевым/отрицательным количеством или суммой исключены")
        df = df.drop(bad.index)
    dups = 0
    if dedupe and not df.empty:
        before = len(df)
        df = df.drop_duplicates(subset=_DEDUP_KEYS)
        dups = before - len(df)
        if dups:
            issues.append(f"удалено {dups} полных дубликатов (проверьте: возможны реальные повторные отгрузки)")
    return df, issues, dups


def summarize_shipments(
    records: List[ProcurementRecord], target_inn: str,
    date_from: Optional[str] = None, date_to: Optional[str] = None,
    region: Optional[str] = None, dedupe: bool = True,
) -> Dict[str, Any]:
    """Цена упаковки/единицы строго по фактическим отгрузкам; контракты — отдельно.
    Усреднение выполняется внутри сопоставимых групп (форма × дозировка × фасовка)."""
    df, issues, dups = _prepare(records, target_inn, date_from, date_to, region, dedupe)
    if df.empty:
        return {"error": "Нет записей по МНН/периоду/региону", "issues": issues}

    sh = df[df["record_type"] == "shipment"].copy()
    ct = df[df["record_type"] == "contract"].copy()

    groups = []
    for (form, strength, pack), g in sh.groupby(["dosage_form", "strength_mg", "pack_size"]):
        packs, total = int(g["packs_qty"].sum()), float(g["total_sum_rub"].sum())
        mg = float(strength * pack * packs)
        groups.append({
            "dosage_form": form, "strength_mg": strength, "pack_size": int(pack),
            "shipments_count": len(g), "packs": packs, "sum_rub": round(total, 2),
            "avg_pack_price_rub": round(total / packs, 2),
            "avg_price_per_mg_rub": round(total / mg, 4) if mg > 0 else None,
            "min_pack_price_rub": round(float((g["total_sum_rub"] / g["packs_qty"]).min()), 2),
            "max_pack_price_rub": round(float((g["total_sum_rub"] / g["packs_qty"]).max()), 2),
        })

    shipped_packs, shipped_sum = int(sh["packs_qty"].sum()), float(sh["total_sum_rub"].sum())
    ctr_sum = float(ct["total_sum_rub"].sum())
    mg_total = float((sh["strength_mg"] * sh["pack_size"] * sh["packs_qty"]).sum())

    by_year = []
    if not sh.empty:
        for y, g in sh.groupby(sh["event_date"].dt.year):
            p = int(g["packs_qty"].sum())
            by_year.append({"year": int(y), "packs": p, "sum_rub": round(float(g["total_sum_rub"].sum()), 2),
                            "avg_pack_price_rub": round(float(g["total_sum_rub"].sum()) / p, 2)})

    if len(groups) > 1:
        issues.append("в выборке несколько фасовок/дозировок: общая цена упаковки смешанная — используйте цену за мг или группы")
    if sh.empty:
        issues.append("нет фактических отгрузок: цена единицы не рассчитана (контракты в цену не подмешиваются)")

    return {
        "inn": target_inn, "data_tag": "наблюдение",
        "period": {"from": str(df["event_date"].min().date()), "to": str(df["event_date"].max().date())},
        "sources": sorted(df["source_name"].unique().tolist()),
        "denominator": {"shipment_records": len(sh), "contract_records": len(ct)},
        "contracts_count": len(ct), "contracts_sum_rub": round(ctr_sum, 2),
        "shipments_count": len(sh), "shipped_packs": shipped_packs, "shipped_sum_rub": round(shipped_sum, 2),
        "fulfillment_ratio_by_sum": round(shipped_sum / ctr_sum, 4) if ctr_sum > 0 else None,
        "avg_pack_price_rub": round(shipped_sum / shipped_packs, 2) if shipped_packs else None,
        "avg_price_per_mg_rub": round(shipped_sum / mg_total, 4) if mg_total > 0 else None,
        "by_group": groups, "by_year": by_year,
        "duplicates_removed": dups, "data_issues": issues,
    }


def allocate_sales_by_indication(
    total_market_packs: int, indication_patient_cycles: Dict[str, float], packs_per_cycle: float,
) -> Dict[str, Any]:
    """Распределение продаж по линиям/показаниям через пациенто-циклы; остаток выделяется явно."""
    if total_market_packs < 0 or packs_per_cycle < 0 or any(v < 0 for v in indication_patient_cycles.values()):
        raise ValueError("Отрицательные значения недопустимы")
    allocated = {k: round(v * packs_per_cycle) for k, v in indication_patient_cycles.items()}
    s = sum(allocated.values())
    rem = total_market_packs - s
    return {
        "data_tag": "оценка",
        "total_market_packs": total_market_packs,
        "allocated_by_indication": allocated,
        "allocated_share": {k: round(v / total_market_packs, 4) for k, v in allocated.items()} if total_market_packs else {},
        "unallocated_remainder_packs": rem,
        "unallocated_share": round(rem / total_market_packs, 4) if total_market_packs else None,
        "warning": "Сумма по показаниям превышает общий объём отгрузок — проверьте допущения по охвату!" if rem < 0 else "OK",
    }


def calc_oms_vmp_layer(
    include_drug_in_ksg: bool, drug_cost_rub: float, ksg_or_vmp_tariff_rub: float,
    brca_ngs_test_rub: float = 0.0, radiation_or_surgery_rub: float = 0.0,
) -> Dict[str, Any]:
    """Слой ОМС/ВМП (Пост. № 2188 на 2026 г.) без двойного учёта препарата, если он входит в КСГ."""
    if min(drug_cost_rub, ksg_or_vmp_tariff_rub, brca_ngs_test_rub, radiation_or_surgery_rub) < 0:
        raise ValueError("Стоимости не могут быть отрицательными")
    items = {"ksg_or_vmp_tariff_rub": ksg_or_vmp_tariff_rub, "brca_ngs_test_rub": brca_ngs_test_rub,
             "radiation_or_surgery_rub": radiation_or_surgery_rub}
    if not include_drug_in_ksg:
        items["drug_cost_rub"] = drug_cost_rub
    note = ("Препарат учтён в составе тарифа КСГ; двойной счёт исключён." if include_drug_in_ksg
            else "Препарат и тариф ОМС/ВМП суммированы раздельными статьями.")
    return {"total_payer_cost_rub": round(sum(items.values()), 2), "components_rub": items,
            "drug_double_counting_excluded": include_drug_in_ksg, "double_counting_check": note,
            "data_tag": "оценка"}


def reconcile_demand_with_shipments(
    model_packs_by_year: Dict[int, float], shipments_summary: Dict[str, Any], tolerance: float = 0.25,
    indication_patient_cycles: Optional[Dict[str, float]] = None, packs_per_cycle: float = 1.0,
) -> Dict[str, Any]:
    """Сверка «снизу вверх» (воронка → упаковки) с «сверху вниз» (фактические отгрузки Курсор/ЕИС).
    Расхождение > tolerance — сигнал пересмотреть допущения охвата/долей. Опционально — распределение по показаниям."""
    actual = {r["year"]: r["packs"] for r in shipments_summary.get("by_year", [])}
    rows = []
    for y, m in sorted(model_packs_by_year.items()):
        a = actual.get(y)
        ratio = (m / a) if a else None
        rows.append({"year": y, "model_packs": round(m, 1), "actual_shipped_packs": a,
                     "model_to_actual": round(ratio, 3) if ratio else None,
                     "status": "нет фактических данных" if a is None else ("OK" if abs(ratio - 1) <= tolerance else "РАСХОЖДЕНИЕ")})
    out = {"data_tag": "оценка vs наблюдение", "tolerance": tolerance, "by_year": rows}
    if indication_patient_cycles and shipments_summary.get("shipped_packs"):
        out["allocation"] = allocate_sales_by_indication(shipments_summary["shipped_packs"], indication_patient_cycles, packs_per_cycle)
    return out
