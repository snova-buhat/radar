"""Веб-приложение радара: FastAPI + статический интерфейс."""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.templating import Jinja2Templates

from radar.config import CLEAN, OUT, ROOT, load_config
from radar.market import compute
from radar.models import AREA_LABELS, MODALITY_LABELS, PHASE_LABELS, STATUS_LABELS

app = FastAPI(title="Радар перспективных лекарственных молекул", version="0.1.0")

STATIC = Path(__file__).parent / "static"
TEMPLATES = Jinja2Templates(directory=Path(__file__).parent / "templates")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _read(name: str, default: Any) -> Any:
    path = OUT / name
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index(request: Request) -> HTMLResponse:
    return radar_page(request)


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


def _page(request: Request, name: str, **context: Any) -> HTMLResponse:
    return TEMPLATES.TemplateResponse(
        request=request,
        name=name,
        context={"request": request, **context},
    )


def _filter_feed_items(
    items: list[dict[str, Any]], q: str = "", area: str = "", phase: str = "", rpj: bool = False
) -> list[dict[str, Any]]:
    query = q.strip().casefold()
    result = []
    for item in items:
        if area and item.get("therapeutic_area") != area:
            continue
        if phase and item.get("max_phase") != phase:
            continue
        searchable = " ".join(
            [
                item.get("display_name", ""),
                item.get("molecule_id", ""),
                *item.get("aliases", []),
                *item.get("conditions", []),
            ]
        ).casefold()
        if query and query not in searchable:
            continue
        if rpj and not any(
            token in searchable for token in ("prostat", "простат", "prostate")
        ):
            continue
        result.append(item)
    return result


def _dossiers() -> list[dict[str, Any]]:
    return _read("dossiers.json", [])


def _get_dossier(molecule_id: str | None) -> dict[str, Any] | None:
    if not molecule_id:
        return None
    return next((d for d in _dossiers() if d.get("molecule_id") == molecule_id), None)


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


@app.get("/radar", response_class=HTMLResponse, include_in_schema=False)
def radar_page(
    request: Request,
    q: str = "",
    area: str = "",
    phase: str = "",
    rpj: bool = False,
) -> HTMLResponse:
    payload = feed()
    labels = meta()["labels"]
    filters = {"q": q, "area": area, "phase": phase, "rpj": rpj}
    items = _filter_feed_items(payload["items"], q, area, phase, rpj)
    latest = payload["slices"][-1] if payload["slices"] else {}
    coverage = latest.get("coverage", {}).get("by_area", {})
    return _page(
        request,
        "radar.html",
        section="radar",
        feed=payload,
        items=items,
        filters=filters,
        area_labels=labels["areas"],
        phase_labels=labels["phases"],
        coverage=coverage,
        max_coverage=max(coverage.values(), default=1),
    )


@app.get("/fragments/radar", response_class=HTMLResponse, include_in_schema=False)
def radar_fragment(
    request: Request,
    q: str = "",
    area: str = "",
    phase: str = "",
    rpj: bool = False,
) -> HTMLResponse:
    items = _filter_feed_items(feed()["items"], q, area, phase, rpj)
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


def _dossier_context(molecule_id: str | None, tab: str = "clinical") -> dict[str, Any]:
    dossier = _get_dossier(molecule_id)
    report = _read("run_report.json", {})
    return {
        "dossier": dossier,
        "dossiers": _dossiers(),
        "tab": tab if tab in {"clinical", "statistics", "quality"} else "clinical",
        "quality": report.get("quality", {}),
        "slice_date": _latest_cutoff(),
        "generated_at": report.get("generated_at"),
    }


@app.get("/dossier", response_class=HTMLResponse, include_in_schema=False)
def dossier_page(request: Request, molecule_id: str | None = None, tab: str = "clinical") -> HTMLResponse:
    context = _dossier_context(molecule_id or (_dossiers()[0]["molecule_id"] if _dossiers() else None), tab)
    return _page(request, "dossier.html", section="dossier", **context)


@app.get("/dossier/{molecule_id}", response_class=HTMLResponse, include_in_schema=False)
def dossier_candidate_page(request: Request, molecule_id: str, tab: str = "clinical") -> HTMLResponse:
    context = _dossier_context(molecule_id, tab)
    if not context["dossier"]:
        raise HTTPException(status_code=404, detail="Досье не построено")
    return _page(request, "dossier.html", section="dossier", **context)


@app.get("/fragments/dossier", response_class=HTMLResponse, include_in_schema=False)
def dossier_selection_fragment(request: Request, molecule_id: str | None = None) -> HTMLResponse:
    return _page(request, "partials/dossier_report.html", **_dossier_context(molecule_id))


@app.get("/fragments/dossier/{molecule_id}", response_class=HTMLResponse, include_in_schema=False)
def dossier_tab_fragment(request: Request, molecule_id: str, tab: str = "clinical") -> HTMLResponse:
    context = _dossier_context(molecule_id, tab)
    if not context["dossier"]:
        raise HTTPException(status_code=404, detail="Досье не построено")
    return _page(request, "partials/dossier_report.html", **context)


@app.get("/dossier/{molecule_id}/print", response_class=HTMLResponse, include_in_schema=False)
def print_dossier(request: Request, molecule_id: str) -> HTMLResponse:
    context = _dossier_context(molecule_id, "clinical")
    if not context["dossier"]:
        raise HTTPException(status_code=404, detail="Досье не построено")
    return _page(request, "print_dossier.html", **context)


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
    price: float | None = Query(default=None, ge=1000, le=1_000_000),
    share: float | None = Query(default=None, ge=0, le=1),
    launch_year: int | None = Query(default=None, ge=2020, le=2100),
) -> HTMLResponse:
    dossiers = _dossiers()
    dossier = _get_dossier(molecule_id or (dossiers[0]["molecule_id"] if dossiers else None))
    market_data, assumptions = _market_for(dossier, price, share, launch_year) if dossier else ({}, {})
    return _page(
        request,
        "economy.html",
        section="economy",
        dossiers=dossiers,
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
    dossier = _get_dossier(molecule_id)
    if not dossier:
        raise HTTPException(status_code=404, detail="Досье не построено")
    market_data, assumptions = _market_for(dossier, price, share, launch_year)
    if not market_data.get("ok"):
        raise HTTPException(status_code=422, detail="Недостаточно данных для экономического расчёта")
    return _page(request, "partials/economy_results.html", dossier=dossier, market=market_data, assumptions=assumptions)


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
    dossier = _get_dossier(molecule_id)
    if not dossier:
        raise HTTPException(status_code=404, detail="Досье не построено")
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
