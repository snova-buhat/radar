"""Сборка вертикального кейса РПЖ в out/prostate.json."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from radar.config import OUT, ROOT

from . import assumptions as cohort_assumptions
from . import cohort, econ
from .loader import load_registry, save_registry
from .scenarios import build_scenarios

OUT_FILE = OUT / "prostate.json"
PATHWAY = ROOT / "data" / "prostate" / "source" / "Prostate_Cancer_Pathway.html"


def _mcrpc_trials(registry: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for t in registry.get("trials", []):
        if (t.get("disease_state") or "").lower() not in {"mcrpc", "mcrpc кости"}:
            continue
        rows.append(
            {
                "id": t["id"],
                "name": t["name"],
                "phase": t["phase"],
                "population": t["population"],
                "n": t["n"],
                "regimen": t["experimental"],
                "comparator": t["control"],
                "endpoint_type": t["endpoint_type"],
                "endpoint_result": t["endpoint_result"],
                "os": t["os"],
                "orr": t["orr"],
                "safety": t["safety"],
                "sources": t.get("sources", []),
                "is_candidate": t["id"] in {"KI-16", "KI-17"},
            }
        )
    return rows


def build(xlsx: Path | None = None) -> dict[str, Any]:
    registry = load_registry(xlsx)
    save_registry(registry)

    coh = cohort.compute(cohort_assumptions.defaults())
    econ_params = econ.defaults()
    scen = build_scenarios(registry)

    analyses = {}
    for item in scen["scenarios"]:
        key = item["key"]
        patients = coh["scenarios"][key]["patients_per_year"]["base"]
        comparator_monthly = (
            econ_params["partner_monthly_rub"]["value"] if item["with_partner"] else None
        )
        analyses[key] = econ.analyze(
            econ_params,
            new_pfs_months=item["pfs_months"]["new"],
            comparator_pfs_months=item["pfs_months"]["comparator"],
            cohort_patients=patients,
            with_partner=item["with_partner"],
            comparator_monthly_rub=comparator_monthly,
        )
        item["economics"] = analyses[key]
        item["patients_per_year"] = coh["scenarios"][key]["patients_per_year"]

    checks = {
        "trials_imported": len(registry["trials"]) >= 30,
        "olaparib_trials_found": all(
            any(t["id"] == tid for t in registry["trials"]) for tid in ("KI-16", "KI-17")
        ),
        "pfs_parsed": all(s["pfs_months"]["new"] > 0 for s in scen["scenarios"]),
        "registration_found": bool(scen["candidate"]["registration"]),
        "cohort_positive": all(
            s["patients_per_year"]["base"] > 0 for s in coh["scenarios"].values()
        ),
        "icer_computed": all(
            (a["incremental"]["icer_rub_per_pfs_year"] or 0) > 0 for a in analyses.values()
        ),
    }

    payload = {
        "module": "prostate",
        "generated_at": registry["meta"]["imported_at"],
        "candidate": scen["candidate"],
        "scenarios": scen["scenarios"],
        "cohort": coh,
        "assumptions": {
            "cohort": cohort_assumptions.overview(),
            "economics": econ.overview(),
        },
        "registry": {
            "meta": registry["meta"],
            "trials": _mcrpc_trials(registry),
            "drugs": registry["drugs"],
            "criteria": registry["criteria"],
            "rf_stats": registry["rf_stats"],
            "rf_notes": registry["rf_notes"],
            "fe_example": registry["fe_example"],
            "usage_rules": registry["usage_rules"],
        },
        "sources": {
            "registry_xlsx": "data/prostate/source/Prostate_Cancer_Trial_Registry.xlsx",
            "pathway_html": "data/prostate/source/Prostate_Cancer_Pathway.html",
            "case_docx": "data/prostate/source/Prostate_Cancer_Data_and_Cases (1).docx",
            "kaprin_2024": cohort_assumptions.KAPRIN_URL,
        },
        "quality": {"checks": checks, "all_passed": all(checks.values())},
        "limitations": [
            "Цены препаратов и часть допущений демонстрационные: заменить выгрузкой ЕИС/ЖНВЛП.",
            "Статус регистрации в ГРЛС не сверен: в источнике указано «не сверен».",
            "Численность mCRPC в РФ публично не публикуется: когорта — модельная оценка.",
            "CER/ICER считаются в ₽ за год rPFS; QALY-блок отдельный и учебный.",
            "Медианы rPFS из разных исследований нельзя сравнивать напрямую между строками.",
        ],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(
        __import__("json").dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    return payload


def load() -> dict[str, Any] | None:
    import json

    if not OUT_FILE.exists():
        return None
    return json.loads(OUT_FILE.read_text(encoding="utf-8"))
