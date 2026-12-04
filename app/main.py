"""Веб-приложение радара: FastAPI + статический интерфейс."""

from __future__ import annotations

import csv
import io
import json
import math
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.templating import Jinja2Templates

from radar import card as card_mod, economics, ondemand, prostate, watchlist
from radar.config import CLEAN, OUT, ROOT, load_config
from radar.market import compute
from radar.models import AREA_LABELS, MODALITY_LABELS, PHASE_LABELS, STATUS_LABELS
from radar.normalize import normalize_name
from radar.pipeline import load_established
from radar.prostate import assumptions as prostate_assumptions
from radar.prostate import cohort as prostate_cohort
from radar.prostate import econ as prostate_econ

app = FastAPI(title="Радар перспективных лекарственных молекул", version="0.1.0")

STATIC = Path(__file__).parent / "static"
TEMPLATES = Jinja2Templates(directory=Path(__file__).parent / "templates")
from radar.presentation_ru import label as ru_label, text as ru_text
TEMPLATES.env.filters['ru_label'] = ru_label
TEMPLATES.env.filters['ru_text'] = ru_text
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _read(name: str, default: Any) -> Any:
    path = OUT / name
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index(request: Request) -> HTMLResponse:
    return catalog_page(request)


@app.get("/api/feed")
def feed() -> dict[str, Any]:
    report = _read("run_report.json", {})
    slices = _read("slices.json", [])
    molecules = _read("feed.json", [])
    dossiers = {d["molecule_id"]: d for d in _read("dossiers.json", [])}
    markets = _read("market.json", {})
    diff = _read("diff.json", {})
    items = []
    for mol in molecules:
        item = dict(mol)
        item["area_label"] = AREA_LABELS.get(mol["therapeutic_area"], mol["therapeutic_area"])
        item["modality_label"] = MODALITY_LABELS.get(mol["modality"], mol["modality"])
        item["phase_label"] = PHASE_LABELS.get(mol["max_phase"], mol["max_phase"])
        item["has_dossier"] = mol["molecule_id"] in dossiers
        item["dossier_action"] = (
            dossiers[mol["molecule_id"]]["recommendation"]["action"]
            if mol["molecule_id"] in dossiers
            else None
        )
        item["market"] = markets.get(mol["molecule_id"])
        items.append(item)
    return {
        "generated_at": report.get("generated_at"),
        "run": {
            "runtime_sec": report.get("runtime_sec"),
            "quality": report.get("quality"),
            "dedup": report.get("dedup"),
            "catalog_quality": report.get('catalog_quality',{}),
            "limitations": report.get("limitations", []),
            "diff": diff.get("summary"),
        },
        "slices": slices,
        "items": items,
    }


@app.get("/api/molecule/{molecule_id}")
def molecule(molecule_id: str) -> dict[str, Any]:
    dossiers = {d["molecule_id"]: d for d in _read("dossiers.json", [])}
    feed_items = {m["molecule_id"]: m for m in _read("feed.json", [])}
    if molecule_id not in feed_items and molecule_id not in dossiers:
        raise HTTPException(status_code=404, detail="Молекула не найдена в выпуске")
    events = _events_latest().get(molecule_id, [])
    return {
        "molecule": feed_items.get(molecule_id),
        "dossier": dossiers.get(molecule_id),
        "events": events,
        "labels": {
            "areas": AREA_LABELS,
            "modalities": MODALITY_LABELS,
            "phases": PHASE_LABELS,
            "statuses": STATUS_LABELS,
        },
    }


@app.get("/api/dossier/{molecule_id}", response_class=PlainTextResponse)
def dossier_markdown(molecule_id: str) -> str:
    dossiers = {d["molecule_id"]: d for d in _read("dossiers.json", [])}
    dossier = dossiers.get(molecule_id)
    if not dossier or not dossier.get("file"):
        raise HTTPException(status_code=404, detail="Досье не построено")
    path = ROOT / dossier["file"]
    if not path.exists():
        raise HTTPException(status_code=404, detail="Файл досье не найден")
    return path.read_text(encoding="utf-8")


@app.get("/api/diff")
def diff() -> dict[str, Any]:
    return _read("diff.json", {})


class MarketRequest(BaseModel):
    population_patients: float
    eligible_fraction: float
    access_rate: float
    share: float
    months: float
    packs_per_month: float
    price_per_pack_rub: float
    launch_year: int | None = None


@app.post("/api/market")
def market(req: MarketRequest) -> dict[str, Any]:
    cfg = load_config()
    return compute(req.model_dump(), cfg["market"]["scenario_multipliers"])


@app.get("/api/market-comparison")
def market_comparison_api() -> dict[str, Any]:
    return _read("market_comparison.json", {"status": "missing", "rows": [], "source_inventory": []})


@app.get("/market-comparison", response_class=HTMLResponse, include_in_schema=False)
def market_comparison_page(request: Request) -> HTMLResponse:
    return RedirectResponse('/catalog',status_code=307)


@app.get("/api/meta")
def meta() -> dict[str, Any]:
    cfg = load_config()
    return {
        "slices": cfg["slices"],
        "window": cfg["window"],
        "scoring": cfg["scoring"],
        "labels": {
            "areas": AREA_LABELS,
            "modalities": MODALITY_LABELS,
            "phases": PHASE_LABELS,
            "statuses": STATUS_LABELS,
        },
    }


class AssumptionIn(BaseModel):
    value: float
    low: float | None = None
    high: float | None = None


class CohortRequest(BaseModel):
    assumptions: dict[str, AssumptionIn] = {}


class EconRequest(BaseModel):
    scenario: str
    params: dict[str, float] = {}
    cohort_patients: float | None = None


def _prostate_payload() -> dict[str, Any]:
    payload = prostate.load()
    if payload is None:
        try:
            payload = prostate.build()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=503,
                detail=f"Кейс РПЖ не собран: {exc}. Выполните python -m radar.cli prostate",
            ) from exc
    return payload


def _economics_payload() -> dict[str, Any]:
    payload = economics.load()
    if payload is None:
        try:
            payload = economics.build_all()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(
                status_code=503,
                detail=f"Экономическая ось не собрана: {exc}. Выполните python -m radar.cli economics",
            ) from exc
    return payload


@app.get("/api/audit")
def quality_audit() -> dict[str, Any]:
    data = _read("quality_audit.json", {})
    if not data:
        raise HTTPException(status_code=404, detail="Аудит не собран: python -m radar.cli reports")
    return data


@app.get("/api/clinical")
def clinical() -> list[dict[str, Any]]:
    return _read("clinical.json", [])


@app.get("/api/statistics")
def statistics() -> dict[str, Any]:
    return _read("statistics.json", {})


@app.get("/api/prostate")
def prostate_case() -> dict[str, Any]:
    return _prostate_payload()


@app.post("/api/prostate/cohort")
def prostate_cohort_calc(req: CohortRequest) -> dict[str, Any]:
    params = prostate_assumptions.defaults()
    for key, item in req.assumptions.items():
        if key in params:
            params[key]["value"] = item.value
            if item.low is not None:
                params[key]["low"] = item.low
            if item.high is not None:
                params[key]["high"] = item.high
    return prostate_cohort.compute(params)


@app.post("/api/prostate/econ")
def prostate_econ_calc(req: EconRequest) -> dict[str, Any]:
    payload = _prostate_payload()
    scenario = next((s for s in payload["scenarios"] if s["key"] == req.scenario), None)
    if not scenario:
        raise HTTPException(status_code=404, detail="Сценарий не найден")

    params = prostate_econ.defaults()
    for key, value in req.params.items():
        if key in params:
            params[key]["value"] = value

    cohort = req.cohort_patients
    if cohort is None:
        cohort = scenario["patients_per_year"]["base"]

    if "comparator_monthly_rub" in req.params:
        comparator = req.params["comparator_monthly_rub"]
    elif scenario["with_partner"]:
        comparator = params["partner_monthly_rub"]["value"]
    else:
        comparator = None

    result = prostate_econ.analyze(
        params,
        new_pfs_months=scenario["pfs_months"]["new"],
        comparator_pfs_months=scenario["pfs_months"]["comparator"],
        cohort_patients=cohort,
        with_partner=scenario["with_partner"],
        comparator_monthly_rub=comparator,
    )
    result["patients_per_year"] = round(cohort, 1)
    return result


@app.get("/api/economics")
def economics_axis() -> dict[str, Any]:
    return _economics_payload()


@app.get("/api/economics/{molecule_id}")
def economics_row(molecule_id: str) -> dict[str, Any]:
    payload = _economics_payload()
    for row in payload.get("rows", []):
        if row.get("molecule_id") == molecule_id:
            return row
    raise HTTPException(status_code=404, detail="Нет экономической оценки для молекулы")


def _page(request: Request, name: str, **context: Any) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(
        request=request,
        name=name,
        context={"request": request, "unread": watchlist.unread_count(), **context},
    )


def _feed_ids() -> set[str]:
    return {item["molecule_id"] for item in _read("feed.json", [])}


def _catalog_items(
    q: str = "", area: str = "", phase: str = "", rpj: bool = False, limit: int = 100
) -> list[dict[str, Any]]:
    feed = _feed_ids()
    items = []
    for row in ondemand.search(q, area, phase, limit=max(limit, 300)):
        searchable = " ".join(
            [
                str(row.get("display_name") or ""),
                str(row.get("molecule_id") or ""),
                " ".join(row.get("aliases") or []),
                " ".join(row.get("conditions") or []),
            ]
        ).casefold()
        if rpj and not any(token in searchable for token in ("prostat", "простат", "prostate")):
            continue
        item = dict(row)
        item["area_label"] = AREA_LABELS.get(row.get("therapeutic_area"), row.get("therapeutic_area"))
        item["modality_label"] = MODALITY_LABELS.get(row.get("modality"), row.get("modality"))
        item["phase_label"] = PHASE_LABELS.get(row.get("max_phase"), row.get("max_phase"))
        item["in_feed"] = row["molecule_id"] in feed
        items.append(item)
        if len(items) >= limit:
            break
    return items


def _dossiers() -> list[dict[str, Any]]:
    return _read("dossiers.json", [])


def _get_dossier(molecule_id: str | None) -> dict[str, Any] | None:
    if not molecule_id:
        return None
    return next((d for d in _dossiers() if d.get("molecule_id") == molecule_id), None)


def _dossier_any(molecule_id: str | None) -> dict[str, Any] | None:
    dossier = _get_dossier(molecule_id)
    if dossier:
        return dossier
    if not molecule_id:
        return None
    try:
        return ondemand.dossier(molecule_id)
    except (KeyError, FileNotFoundError, ValueError):
        return None


def _dossier_choices(limit: int = 20) -> list[dict[str, Any]]:
    built = _dossiers()
    seen = {item["molecule_id"] for item in built}
    choices = [
        {"molecule_id": item["molecule_id"], "name": item.get("name"), "score": item.get("score"),
         "built": True}
        for item in built
    ]
    for row in ondemand.catalog()[:limit]:
        if row["molecule_id"] in seen:
            continue
        choices.append(
            {"molecule_id": row["molecule_id"], "name": row.get("display_name"),
             "score": row.get("score"), "built": False}
        )
    return choices


def _latest_cutoff() -> str | None:
    slices = _read("slices.json", [])
    return slices[-1].get("cutoff") if slices else None


def _change_rows() -> list[dict[str, Any]]:
    diff_data = _read("diff.json", {})
    rows = [
        {
            "name": item.get("name") or item.get("display_name") or item.get("molecule_id"),
            "area": item.get("area"),
            "date": item.get("last_event_date"),
            "event": "Появление новой молекулы",
        }
        for item in diff_data.get("new_molecules", [])[:30]
    ]
    for item in diff_data.get("changes", [])[:30]:
        changes = item.get("changes", {})
        parts = []
        if changes.get("new_trials"):
            parts.append(f"+{changes['new_trials']} новых КИ")
        if changes.get("phase_up"):
            phase = changes["phase_up"]
            parts.append(f"рост фазы до {phase.get('to', phase) if isinstance(phase, dict) else phase}")
        if changes.get("negative_status"):
            parts.append(f"статус {changes['negative_status']}")
        if changes.get("new_countries"):
            parts.append("новые страны: " + ", ".join(changes["new_countries"]))
        rows.append(
            {
                "name": item.get("name") or item.get("display_name") or item.get("molecule_id"),
                "area": item.get("area"),
                "date": item.get("last_event_date"),
                "event": "; ".join(parts) or "Изменение клинических данных",
            }
        )
    return rows


@app.get("/catalog", response_class=HTMLResponse, include_in_schema=False)
def catalog_page(
    request: Request,
    q: str = "",
    area: str = "",
    phase: str = "",
    rpj: bool = False,
) -> HTMLResponse:
    payload = feed()
    labels = meta()["labels"]
    filters = {"q": q, "area": area, "phase": phase, "rpj": rpj}
    items = _catalog_items(q, area, phase, rpj)
    latest = payload["slices"][-1] if payload["slices"] else {}
    coverage = {}
    for row in ondemand.catalog():
        area_code=row.get('therapeutic_area')
        coverage[area_code]=coverage.get(area_code,0)+row.get('n_events',0)
    return _page(
        request,
        "radar.html",
        section="catalog",
        feed=payload,
        items=items,
        total_catalog=len(ondemand.catalog()),
        in_feed=len(_feed_ids()),
        filters=filters,
        area_labels=labels["areas"],
        phase_labels=labels["phases"],
        coverage=coverage,
        max_coverage=max(coverage.values(), default=1),
        catalog_quality=payload.get('run',{}).get('catalog_quality',{}),
    )


@app.get("/fragments/catalog", response_class=HTMLResponse, include_in_schema=False)
def catalog_fragment(
    request: Request,
    q: str = "",
    area: str = "",
    phase: str = "",
    rpj: bool = False,
) -> HTMLResponse:
    items = _catalog_items(q, area, phase, rpj)
    return _page(
        request,
        "partials/radar_table.html",
        items=items,
        filters={"q": q, "area": area, "phase": phase, "rpj": rpj},
    )


@app.get("/slices", response_class=HTMLResponse, include_in_schema=False)
def slices_page(request: Request) -> HTMLResponse:
    payload = feed()
    labels = meta()["labels"]["areas"]
    return _page(request, "slices.html", section="slices", feed=payload, area_labels=labels, changes=_change_rows())


def _dossier_context(molecule_id: str | None, tab: str = "card") -> dict[str, Any]:
    dossier = _dossier_any(molecule_id)
    report = _read("run_report.json", {})
    validation = next(
        (row for row in _read("clinical.json", []) if row.get("molecule_id") == molecule_id),
        None,
    )
    economics_row = next(
        (row for row in _read("economics.json", {}).get("rows", [])
         if row.get("molecule_id") == molecule_id),
        None,
    )
    card = None
    if dossier:
        try:
            card = card_mod.build_card(dossier, economics_row=economics_row, validation=validation)
        except (KeyError, ValueError, TypeError):
            card = None
    return {
        "dossier": dossier,
        "dossiers": _dossiers(),
        "choices": _dossier_choices(),
        "card": card,
        "tab": tab if tab in {"card", "clinical", "statistics", "quality"} else "card",
        "validation": validation,
        "quality": report.get("quality", {}),
        "slice_date": _latest_cutoff(),
        "generated_at": report.get("generated_at"),
    }


@app.get("/dossier", response_class=HTMLResponse, include_in_schema=False)
def dossier_page(
    request: Request,
    molecule_id: str | None = None,
    tab: str = "card",
    q: str = "",
) -> HTMLResponse:
    matches = _catalog_items(q, limit=30) if q else []
    default_id = molecule_id or (_dossiers()[0]["molecule_id"] if _dossiers() else None)
    context = _dossier_context(default_id, tab)
    return _page(request, "dossier.html", section="dossier", matches=matches, q=q, **context)


@app.get("/dossier/{molecule_id}", response_class=HTMLResponse, include_in_schema=False)
def dossier_candidate_page(request: Request, molecule_id: str, tab: str = "card") -> HTMLResponse:
    context = _dossier_context(molecule_id, tab)
    if not context["dossier"]:
        raise HTTPException(status_code=404, detail="Досье не построено")
    return _page(request, "dossier.html", section="dossier", matches=[], q="", **context)


@app.get("/fragments/dossier", response_class=HTMLResponse, include_in_schema=False)
def dossier_selection_fragment(request: Request, molecule_id: str | None = None) -> HTMLResponse:
    return _page(request, "partials/dossier_report.html", **_dossier_context(molecule_id))


@app.get("/fragments/dossier/{molecule_id}", response_class=HTMLResponse, include_in_schema=False)
def dossier_tab_fragment(request: Request, molecule_id: str, tab: str = "card") -> HTMLResponse:
    context = _dossier_context(molecule_id, tab)
    if not context["dossier"]:
        raise HTTPException(status_code=404, detail="Досье не построено")
    return _page(request, "partials/dossier_report.html", **context)


@app.get("/dossier/{molecule_id}/print", response_class=HTMLResponse, include_in_schema=False)
def print_dossier(request: Request, molecule_id: str) -> HTMLResponse:
    context = _dossier_context(molecule_id, "card")
    if not context["dossier"]:
        raise HTTPException(status_code=404, detail="Досье не построено")
    return _page(request, "print_dossier.html", **context)


def _card_for(molecule_id: str) -> dict[str, Any]:
    context = _dossier_context(molecule_id, "card")
    if not context["dossier"]:
        raise HTTPException(status_code=404, detail="Молекула не найдена в каталоге")
    if not context["card"]:
        raise HTTPException(status_code=422, detail="Недостаточно данных для карточки")
    return context["card"]


@app.get("/exports/dossier/{molecule_id}.pdf", include_in_schema=False)
def dossier_pdf(molecule_id: str) -> Response:
    card = _card_for(molecule_id)
    filename = f"card-{molecule_id}.pdf"
    return Response(
        content=card_mod.render_pdf(card),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/exports/dossier/{molecule_id}.xlsx", include_in_schema=False)
def dossier_xlsx(molecule_id: str) -> Response:
    card = _card_for(molecule_id)
    filename = f"card-{molecule_id}.xlsx"
    return Response(
        content=card_mod.render_xlsx(card),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/catalog")
def catalog_api(q: str = "", area: str = "", phase: str = "", limit: int = 50) -> dict[str, Any]:
    items = _catalog_items(q, area, phase, False, limit=max(1, min(limit, 200)))
    return {"total": len(ondemand.catalog()), "items": items}


@app.get("/watchlist", response_class=HTMLResponse, include_in_schema=False)
def watchlist_page(request: Request) -> HTMLResponse:
    payload = watchlist.refresh()
    return _page(
        request,
        "watchlist.html",
        section="watchlist",
        watch=watchlist.load(),
        notifications=payload,
    )


@app.post("/watch/{molecule_id}", include_in_schema=False)
def watch_molecule(molecule_id: str) -> RedirectResponse:
    try:
        watchlist.subscribe(molecule_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return RedirectResponse(f"/dossier/{molecule_id}?tab=card", status_code=303)


@app.post("/unwatch/{molecule_id}", include_in_schema=False)
def unwatch_molecule(molecule_id: str) -> RedirectResponse:
    watchlist.unsubscribe(molecule_id)
    return RedirectResponse("/watchlist", status_code=303)


@app.post("/notifications/read", include_in_schema=False)
def read_notifications(item_id: str = "") -> RedirectResponse:
    watchlist.mark_read(item_id or None)
    return RedirectResponse("/watchlist", status_code=303)


@app.get("/api/watchlist")
def watchlist_api() -> dict[str, Any]:
    return {"subscriptions": watchlist.load()["subscriptions"],
            "notifications": watchlist.notifications()}


@app.get("/api/notifications")
def notifications_api() -> dict[str, Any]:
    return watchlist.notifications()


def _market_for(dossier: dict[str, Any], price: float | None, share: float | None, launch_year: int | None) -> tuple[dict[str, Any], dict[str, Any]]:
    market_data = dossier.get("market") or {}
    assumptions = dict(market_data.get("assumptions") or {})
    if not market_data.get("ok") or not assumptions:
        return market_data, assumptions
    if price is not None:
        assumptions["price_per_pack_rub"] = price
    if share is not None:
        assumptions["share"] = share
    if launch_year is not None:
        assumptions["launch_year"] = launch_year
    cfg = load_config()
    return compute(assumptions, cfg["market"]["scenario_multipliers"]), assumptions


@app.get("/economy", response_class=HTMLResponse, include_in_schema=False)
def economy_page(
    request: Request,
    molecule_id: str | None = None,
    q: str = "",
    price: float | None = Query(default=None, ge=1000, le=1_000_000),
    share: float | None = Query(default=None, ge=0, le=1),
    launch_year: int | None = Query(default=None, ge=2020, le=2100),
) -> HTMLResponse:
    built = _dossiers()
    dossier = _dossier_any(molecule_id or (built[0]["molecule_id"] if built else None))
    market_data, assumptions = _market_for(dossier, price, share, launch_year) if dossier else ({}, {})
    return _page(
        request,
        "economy.html",
        section="economy",
        dossiers=built,
        choices=_dossier_choices(20),
        matches=_catalog_items(q, limit=20) if q else [],
        q=q,
        dossier=dossier,
        market=market_data,
        assumptions=assumptions,
        current_year=date.today().year,
    )


@app.get("/fragments/economy/{molecule_id}", response_class=HTMLResponse, include_in_schema=False)
def economy_fragment(
    request: Request,
    molecule_id: str,
    price: float | None = Query(default=None, ge=1000, le=1_000_000),
    share: float | None = Query(default=None, ge=0, le=1),
    launch_year: int | None = Query(default=None, ge=2020, le=2100),
) -> HTMLResponse:
    dossier = _dossier_any(molecule_id)
    if not dossier:
        raise HTTPException(status_code=404, detail="Молекула не найдена в каталоге")
    market_data, assumptions = _market_for(dossier, price, share, launch_year)
    if not market_data.get("ok"):
        raise HTTPException(status_code=422, detail="Недостаточно данных для экономического расчёта")
    return _page(request, "partials/economy_results.html", dossier=dossier, market=market_data, assumptions=assumptions, oob_update=True)


QUADRANT_LABELS = {
    "priority": ("Приоритет", "обе оси сильные"),
    "science_only": ("Наука сильна", "экономика не сходится"),
    "economics_only": ("Экономика сильна", "доказательств мало"),
    "low_both": ("Обе оси слабые", "ни наука, ни экономика"),
    "econ_not_assessed": ("Экономика не оценена", "нет профиля"),
    "science_not_assessed": ("Наука не оценена", "нет среза"),
}


def _economics_rows(payload: dict[str, Any], quadrant: str) -> list[dict[str, Any]]:
    rows = payload.get("rows", [])
    if quadrant:
        rows = [row for row in rows if row.get("quadrant") == quadrant]
    return rows


def _economics_points(payload: dict[str, Any]) -> list[dict[str, Any]]:
    from radar.visualization import radar_points
    return radar_points(payload)


@app.get("/prostate", response_class=HTMLResponse, include_in_schema=False)
def prostate_page(request: Request) -> HTMLResponse:
    return _page(request, "prostate.html", section="prostate", payload=_prostate_payload())


DECISION_LABELS = {
    "собственная разработка": "Разработка",
    "лицензирование": "Лицензирование",
    "производство": "Производство",
    "наблюдать": "Наблюдать",
    "снизить приоритет": "Снизить приоритет",
}


def _decision_row(row: dict[str, Any]) -> dict[str, Any]:
    dossier = _dossier_any(row["molecule_id"])
    recommendation = (dossier or {}).get("recommendation") or {}
    action = recommendation.get("action") or "нет данных"
    conclusion = ""
    if dossier:
        try:
            conclusion = card_mod.build_card(dossier).get("conclusion", "")
        except (KeyError, ValueError, TypeError):
            conclusion = ""
    return {
        **row,
        "decision": {
            **recommendation,
            "action": action,
            "label": DECISION_LABELS.get(action, action),
            "rationale": recommendation.get("rationale", ""),
            "risk": recommendation.get("main_risk", ""),
            "conclusion": recommendation.get('rationale') or conclusion,
            "triggers": recommendation.get("revision_triggers", []),
            "maturity": "draft",
        },
    }


def _dss_rows(limit: int = 10) -> list[dict[str, Any]]:
    payload = _economics_payload()
    feed = _feed_ids()
    established = load_established()
    ranked = sorted(
        (row for row in payload.get("rows", []) if (row.get("science") or {}).get("score") is not None),
        key=lambda row: (row["molecule_id"] in feed, row["science"]["score"]),
        reverse=True,
    )
    result = []
    for row in ranked:
        if len(result) >= limit:
            break
        if normalize_name(row.get("name") or "") in established:
            continue
        result.append(_decision_row(row))
    return result


def _selected_decision(molecule_id: str | None) -> dict[str, Any] | None:
    if not molecule_id:
        return None
    payload = _economics_payload()
    row = next((item for item in payload.get("rows", []) if item.get("molecule_id") == molecule_id), None)
    if row:
        return _decision_row(row)
    catalog_row = next((item for item in ondemand.catalog() if item["molecule_id"] == molecule_id), None)
    if not catalog_row:
        return None
    return _decision_row(
        {
            "molecule_id": catalog_row["molecule_id"],
            "name": catalog_row.get("display_name"),
            "condition": catalog_row.get("therapeutic_area"),
            "science": {
                "score": catalog_row.get("score"),
                "phase": catalog_row.get("max_phase"),
                "area": catalog_row.get("therapeutic_area"),
                "name": catalog_row.get("display_name"),
                "verdict": None,
            },
            "economics": {"status": "not_assessed", "score": None, "mode": None},
            "quadrant": "econ_not_assessed",
        }
    )


@app.get("/radar", response_class=HTMLResponse, include_in_schema=False)
def radar_page(
    request: Request, quadrant: str = "", molecule_id: str | None = None, q: str = ""
) -> HTMLResponse:
    payload = _economics_payload()
    rows = _dss_rows(10)
    selected = _selected_decision(molecule_id) or (rows[0] if rows else None)
    return _page(
        request,
        "economics.html",
        section="radar",
        payload=payload,
        rows=rows,
        selected=selected,
        matches=_catalog_items(q, limit=20) if q else [],
        q=q,
        points=_economics_points(payload),
        quadrant=quadrant,
        labels=QUADRANT_LABELS,
    )


@app.get("/fragments/radar", response_class=HTMLResponse, include_in_schema=False)
def radar_axis_fragment(request: Request, quadrant: str = "") -> HTMLResponse:
    return _page(
        request,
        "partials/radar_candidates.html",
        rows=_dss_rows(10),
        quadrant=quadrant,
        labels=QUADRANT_LABELS,
    )


@app.get("/quality", response_class=HTMLResponse, include_in_schema=False)
def quality_page(request: Request) -> HTMLResponse:
    audit = _read("quality_audit.json", {})
    return _page(request, "quality.html", section="quality", audit=audit,
                 dedup=_read('run_report.json',{}).get('dedup',{}), catalog_quality=_read('run_report.json',{}).get('catalog_quality',{}),
                 recalculation=_read('recalculation_report.json',{}))


@app.get("/economics", include_in_schema=False)
def economics_redirect() -> RedirectResponse:
    return RedirectResponse("/radar", status_code=308)


@app.get("/fragments/economics", include_in_schema=False)
def economics_fragment_redirect() -> RedirectResponse:
    return RedirectResponse("/fragments/radar", status_code=308)


def _csv_response(filename: str, rows: list[list[Any]]) -> StreamingResponse:
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerows(rows)
    content = ("\ufeff" + output.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(content),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/exports/slices.json", include_in_schema=False)
def export_slices_json() -> JSONResponse:
    return JSONResponse(
        {"slices": _read("slices.json", []), "diff": _read("diff.json", {})},
        headers={"Content-Disposition": 'attachment; filename="radar-slices-diff.json"'},
    )


@app.get("/exports/slices.csv", include_in_schema=False)
def export_slices_csv() -> StreamingResponse:
    slices = _read("slices.json", [])
    rows: list[list[Any]] = [["Срез", "Дата", "Событий", "Молекул", "Сырьевых записей", "Источники"]]
    for item in slices:
        sources = " | ".join(f"{source.get('source')}: {source.get('status')}" for source in item.get("sources", []))
        counts = item.get("counts", {})
        rows.append([item.get("label"), item.get("cutoff"), counts.get("events"), counts.get("molecules"), counts.get("raw_records"), sources])
    return _csv_response("radar-slices.csv", rows)


@app.get("/exports/dossier/{molecule_id}.csv", include_in_schema=False)
def export_dossier_csv(molecule_id: str) -> StreamingResponse:
    dossier = _get_dossier(molecule_id)
    if not dossier:
        raise HTTPException(status_code=404, detail="Досье не построено")
    rec = dossier.get("recommendation", {})
    rows = [["Показатель", "Значение"], ["Кандидат", dossier.get("name")], ["ID", molecule_id], ["Срез", _latest_cutoff()], ["Направление", dossier.get("area")], ["Фаза", dossier.get("max_phase")], ["Приоритет", dossier.get("score")], ["Рекомендуемое решение", rec.get("action")], ["Основной риск", rec.get("main_risk")]]
    return _csv_response(f"dossier-{molecule_id}.csv", rows)


@app.get("/exports/economy/{molecule_id}.csv", include_in_schema=False)
def export_economy_csv(
    molecule_id: str,
    price: float | None = Query(default=None, ge=1000, le=1_000_000),
    share: float | None = Query(default=None, ge=0, le=1),
    launch_year: int | None = Query(default=None, ge=2020, le=2100),
) -> StreamingResponse:
    dossier = _dossier_any(molecule_id)
    if not dossier:
        raise HTTPException(status_code=404, detail="Молекула не найдена в каталоге")
    market_data, assumptions = _market_for(dossier, price, share, launch_year)
    rows: list[list[Any]] = [["Кандидат", dossier.get("name")], ["Срез", _latest_cutoff()], [], ["Параметр", "Значение"]]
    rows.extend([[key, value] for key, value in assumptions.items()])
    rows.append([])
    rows.append(["Сценарий", "Доступ", "Доля", "Пациенты", "Упаковки", "Цена, руб.", "Выручка, млн руб."])
    labels = {"low": "Низкий", "base": "Базовый", "high": "Высокий"}
    for key, values in market_data.get("scenarios", {}).items():
        rows.append([labels.get(key, key), values.get("access_rate"), values.get("share"), values.get("patients_treated"), values.get("packs"), values.get("price_per_pack_rub"), values.get("revenue_mln_rub")])
    return _csv_response(f"economy-{molecule_id}.csv", rows)


@lru_cache(maxsize=4)
def _events_cached(slice_id: str, mtime: float) -> dict[str, list[dict[str, Any]]]:
    path = CLEAN / slice_id / "events.csv"
    if not path.exists():
        return {}
    df = pd.read_csv(path)
    df["extraction"] = df["extraction"].apply(lambda x: json.loads(x) if isinstance(x, str) else {})
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in df.to_dict(orient="records"):
        grouped.setdefault(row["molecule_id"], []).append(row)
    return grouped


def _events_latest() -> dict[str, list[dict[str, Any]]]:
    slices = _read("slices.json", [])
    if not slices:
        return {}
    latest = slices[-1].get("slice_id") or slices[-1].get("id")
    path = CLEAN / latest / "events.csv"
    if not path.exists():
        return {}
    return _events_cached(latest, path.stat().st_mtime)


def run(host: str = "127.0.0.1", port: int = 8000) -> None:  # pragma: no cover
    import uvicorn

    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":  # pragma: no cover
    run()
