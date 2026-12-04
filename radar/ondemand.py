"""Каталог молекул и досье по требованию.

Раньше поиск и досье были ограничены выпуском из 3–5 молекул. Здесь любой
кандидат из очищенного среза получает досье, карточку и экспорт без пересборки
всего пайплайна.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from .config import CLEAN, DATA, OUT, load_config
from .dossier import build_dossier
from .market import compute, defaults_for
from .models import Event, Molecule
from .russian import RussianData

LIST_FIELDS = {"conditions", "countries", "molecule_aliases", "aliases", "events"}
JSON_FIELDS = {"extraction", "delta", "score_breakdown", "statuses", "n_trials_by_country"}


def _split(value: Any) -> list[str]:
    if isinstance(value, list):
        return value
    if not isinstance(value, str) or not value.strip():
        return []
    return [part.strip() for part in value.split(";") if part.strip()]


def _json(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return default


def latest_slice() -> str:
    path = OUT / "slices.json"
    if not path.exists():
        raise FileNotFoundError("Нет out/slices.json: сначала выполните radar run")
    slices = json.loads(path.read_text(encoding="utf-8"))
    return slices[-1].get("slice_id") or slices[-1]["id"]


def _mtime(slice_id: str) -> float:
    path = CLEAN / slice_id / "molecules.csv"
    if not path.exists():
        raise FileNotFoundError(f"Нет очищенных данных для среза {slice_id}")
    return path.stat().st_mtime


@lru_cache(maxsize=4)
def _read_catalog(slice_id: str, mtime: float) -> tuple[dict[str, Any], ...]:
    df = pd.read_csv(CLEAN / slice_id / "molecules.csv")
    event_path=CLEAN / slice_id / 'events.csv'
    sources={}
    if event_path.exists():
        for e in pd.read_csv(event_path,keep_default_na=False).to_dict(orient='records'):
            ext=_json(e.get('extraction'),{})
            sources.setdefault(e['molecule_id'],[]).append({'source':e['source'],'registry_id':e['registry_id'],
                'url':e['source_url'],'countries':_split(e.get('countries')),
                'origin':(ext.get('site_geography') or {}).get('origin','legacy_countries_field_unverified')})
    rows = []
    for raw in df.to_dict(orient="records"):
        for field in LIST_FIELDS:
            if field in raw:
                raw[field] = _split(raw.get(field))
        for field, default in (("delta", {}), ("score_breakdown", {}), ("statuses", {}),
                               ("n_trials_by_country", {})):
            if field in raw:
                raw[field] = _json(raw.get(field), default)
        score=raw.get("score")
        raw["score"] = None if score is None or pd.isna(score) else float(score)
        raw["n_events"] = int(raw.get("n_events") or 0)
        raw['site_countries']=sorted((raw.get('n_trials_by_country') or {}).keys())
        raw['geography_origin']='aggregated_event_site_countries; never registry.geography'
        raw['study_sources']=sources.get(raw['molecule_id'],[])
        rows.append(raw)
    rows.sort(key=lambda row: (row["score"] is None, -(row["score"] or 0), row["molecule_id"]))
    return tuple(rows)


def catalog(slice_id: str | None = None, include_excluded: bool = False) -> tuple[dict[str, Any], ...]:
    sid = slice_id or latest_slice()
    rows=_read_catalog(sid, _mtime(sid))
    return rows if include_excluded else tuple(r for r in rows if r.get('modality')=='small_molecule')


def find(molecule_id: str, slice_id: str | None = None) -> dict[str, Any] | None:
    return next((row for row in catalog(slice_id, include_excluded=True) if row["molecule_id"] == molecule_id), None)


def search(
    query: str = "",
    area: str = "",
    phase: str = "",
    limit: int = 100,
    slice_id: str | None = None,
) -> list[dict[str, Any]]:
    needle = query.strip().casefold()
    result = []
    for row in catalog(slice_id):
        if area and row.get("therapeutic_area") != area:
            continue
        if phase and row.get("max_phase") != phase:
            continue
        haystack = " ".join(
            [
                str(row.get("display_name") or ""),
                str(row.get("molecule_id") or ""),
                " ".join(row.get("aliases") or []),
                " ".join(row.get("conditions") or []),
            ]
        ).casefold()
        if needle and needle not in haystack:
            continue
        result.append(row)
        if len(result) >= limit:
            break
    if needle:
        result.sort(
            key=lambda row: (
                str(row.get("display_name") or "").casefold() != needle,
                len(str(row.get("display_name") or "")),
                -(row.get("score") or 0),
            )
        )
    return result


@lru_cache(maxsize=4)
def _events_frame(slice_id: str, mtime: float) -> pd.DataFrame:
    return pd.read_csv(CLEAN / slice_id / "events.csv")


def events_for(molecule_id: str, slice_id: str | None = None) -> list[Event]:
    sid = slice_id or latest_slice()
    df = _events_frame(sid, _mtime(sid))
    df = df[df["molecule_id"] == molecule_id]
    events = []
    for raw in df.to_dict(orient="records"):
        raw["conditions"] = _split(raw.get("conditions"))
        raw["countries"] = _split(raw.get("countries"))
        raw["molecule_aliases"] = _split(raw.get("molecule_aliases"))
        raw["extraction"] = _json(raw.get("extraction"), {})
        for key in ("enrollment", "primary_completion_date", "start_date", "posted_date"):
            if pd.isna(raw.get(key)):
                raw[key] = None
        if pd.notna(raw.get("enrollment")):
            raw["enrollment"] = int(raw["enrollment"])
        events.append(Event(**{key: raw.get(key) for key in Event.__dataclass_fields__}))
    return events


def _market_seed() -> dict[str, Any]:
    path = DATA / "market_seed.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _to_molecule(row: dict[str, Any]) -> Molecule:
    return Molecule(
        molecule_id=row["molecule_id"],
        display_name=row.get("display_name") or row["molecule_id"],
        aliases=row.get("aliases") or [],
        therapeutic_area=row.get("therapeutic_area") or "other",
        modality=row.get("modality") or "other",
        max_phase=row.get("max_phase") or "n/a",
        n_events=int(row.get("n_events") or 0),
        n_trials_by_country=row.get("n_trials_by_country") or {},
        sponsors=row.get("sponsors") if isinstance(row.get("sponsors"), list) else _split(row.get("sponsors")),
        sponsor_classes=row.get("sponsor_classes") if isinstance(row.get("sponsor_classes"), list) else _split(row.get("sponsor_classes")),
        conditions=row.get("conditions") or [],
        first_event_date=row.get("first_event_date"),
        last_event_date=row.get("last_event_date"),
        statuses=row.get("statuses") or {},
        delta=row.get("delta") or {},
        score=float(row["score"]) if row.get("score") is not None else None,
        score_breakdown=row.get("score_breakdown") or {},
        data_gaps=row.get("data_gaps") if isinstance(row.get("data_gaps"), list) else _split(row.get("data_gaps")),
        events=row.get("events") if isinstance(row.get("events"), list) else _split(row.get("events")),
    )


@lru_cache(maxsize=64)
def _dossier_cached(slice_id: str, mid: str, mtime: float) -> dict[str, Any]:
    row = find(mid, slice_id)
    if row is None:
        raise KeyError(f"Молекула {mid} не найдена в срезе {slice_id}")
    mol = _to_molecule(row)
    events = events_for(mid, slice_id)
    cfg = load_config()
    assumptions = defaults_for(mol.therapeutic_area, _market_seed())
    market = compute(assumptions, cfg["market"]["scenario_multipliers"])
    ru_access = RussianData().ru_access_view({mol.therapeutic_area})
    dossier = build_dossier(mol, events, market, ru_access)
    dossier["file"] = None
    dossier["on_demand"] = True
    dossier["slice_id"] = slice_id
    return dossier


def dossier(molecule_id: str, slice_id: str | None = None) -> dict[str, Any]:
    sid = slice_id or latest_slice()
    return _dossier_cached(sid, molecule_id, _mtime(sid))
