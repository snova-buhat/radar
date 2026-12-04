"""Коннектор ClinicalTrials.gov API v2.

Срез восстанавливается по дате последнего обновления записи: в срез попадают
только записи, обновлённые не позже даты среза. Это приближение к историческому
состоянию реестра — CT.gov не хранит полную историю версий, ограничение
зафиксировано в отчёте запуска.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any, Iterator

from ..config import RAW
from ..httpcache import get_json
from ..models import utc_now
from .base import SourceResult

API = "https://clinicaltrials.gov/api/v2/studies"

FIELDS = ",".join(
    [
        "NCTId", "Acronym", "BriefTitle", "OfficialTitle", "OrgStudyId",
        "OverallStatus", "WhyStopped", "StartDate", "PrimaryCompletionDate",
        "CompletionDate", "StudyFirstPostDate", "LastUpdatePostDate",
        "LeadSponsorName", "LeadSponsorClass", "Condition", "InterventionName",
        "InterventionType", "InterventionOtherName", "EnrollmentCount",
        "EnrollmentType", "StudyType", "Phase", "DesignAllocation",
        "DesignInterventionModel", "DesignMasking", "PrimaryOutcomeMeasure",
        "BriefSummary", "EligibilityCriteria", "LocationCountry",
    ]
)


def build_query(window_start: str, cutoff: str, phases: list[str]) -> str:
    phase_expr = " OR ".join(phases)
    return (
        f"AREA[Phase]({phase_expr})"
        f" AND AREA[StudyType]INTERVENTIONAL"
        f" AND AREA[StartDate]RANGE[{window_start},MAX]"
        f" AND AREA[LastUpdatePostDate]RANGE[MIN,{cutoff}]"
    )


def fetch_slice(
    slice_id: str,
    *,
    window_start: str,
    cutoff: str,
    phases: list[str],
    page_size: int = 1000,
    max_pages: int = 30,
    use_cache: bool = True,
    save_raw: bool = True,
) -> SourceResult:
    query = build_query(window_start, cutoff, phases)
    raw_dir = RAW / slice_id
    if save_raw:
        raw_dir.mkdir(parents=True, exist_ok=True)

    studies: list[dict[str, Any]] = []
    token: str | None = None
    pages = 0
    page_meta: list[dict[str, Any]] = []

    while pages < max_pages:
        params: dict[str, Any] = {
            "filter.advanced": query,
            "pageSize": page_size,
            "fields": FIELDS,
        }
        if token:
            params["pageToken"] = token
        try:
            resp = get_json(API, params, timeout=90, use_cache=use_cache)
        except RuntimeError as exc:
            if studies:
                return SourceResult(
                    source="clinicaltrials_gov",
                    geography="US",
                    status="live",
                    records=studies,
                    note=f"Частичная загрузка: {exc}",
                    url=API,
                )
            return SourceResult(
                source="clinicaltrials_gov",
                geography="US",
                status="unavailable",
                records=[],
                note=str(exc),
                url=API,
            )

        payload = resp.payload
        batch = payload.get("studies", [])
        studies.extend(batch)
        token = payload.get("nextPageToken")
        pages += 1
        page_meta.append(
            {"page": pages, "records": len(batch), "fetched_at": resp.fetched_at, "url": resp.url}
        )
        if save_raw:
            with gzip.open(raw_dir / f"page_{pages:03d}.json.gz", "wt", encoding="utf-8") as fh:
                json.dump(
                    {"url": resp.url, "fetched_at": resp.fetched_at, "payload": payload},
                    fh,
                    ensure_ascii=False,
                )
        if not batch or not token:
            break

    if save_raw:
        (raw_dir / "meta.json").write_text(
            json.dumps(
                {
                    "slice_id": slice_id,
                    "source": "clinicaltrials_gov",
                    "query": query,
                    "window_start": window_start,
                    "cutoff": cutoff,
                    "pages": page_meta,
                    "records": len(studies),
                    "built_at": utc_now(),
                    "limitation": (
                        "Историческое состояние восстановлено по LastUpdatePostDate; "
                        "промежуточные версии записей недоступны."
                    ),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    return SourceResult(
        source="clinicaltrials_gov",
        geography="US",
        status="live",
        records=studies,
        note=f"Страниц: {pages}, записей: {len(studies)}",
        url=API,
        fetched_at=page_meta[-1]["fetched_at"] if page_meta else utc_now(),
        coverage_type="international_registry_records",
    )


def iter_raw_pages(slice_id: str) -> Iterator[dict[str, Any]]:
    raw_dir = RAW / slice_id
    for path in sorted(raw_dir.glob("page_*.json*")):
        if path.suffix == ".gz":
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                yield json.load(fh)
        else:
            yield json.loads(path.read_text(encoding="utf-8"))


def load_raw_slice(slice_id: str) -> SourceResult | None:
    """Читает ранее скачанный срез без обращения к сети."""
    raw_dir = RAW / slice_id
    if not raw_dir.exists() or not list(raw_dir.glob("page_*.json*")):
        return None
    records: list[dict[str, Any]] = []
    fetched: str | None = None
    for page in iter_raw_pages(slice_id):
        records.extend(page["payload"].get("studies", []))
        fetched = page.get("fetched_at") or fetched
    return SourceResult(
        source="clinicaltrials_gov",
        geography="US",
        status="cache",
        records=records,
        note="Прочитано из локального снимка без обращения к сети",
        url=API,
        fetched_at=fetched or utc_now(),
        coverage_type="international_registry_records",
    )


def to_event_rows(study: dict[str, Any]) -> dict[str, Any]:
    """Разворачивает запись CT.gov в плоский набор полей."""
    ps = study.get("protocolSection", {})
    ident = ps.get("identificationModule", {})
    status = ps.get("statusModule", {})
    design = ps.get("designModule", {})
    sponsor = ps.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {}) or {}
    interventions = ps.get("armsInterventionsModule", {}).get("interventions", []) or []
    locations = ps.get("contactsLocationsModule", {}).get("locations", []) or []
    outcomes = ps.get("outcomesModule", {}).get("primaryOutcomes", []) or []
    eligibility = ps.get("eligibilityModule", {}) or {}

    countries = sorted({loc.get("country") for loc in locations if loc.get("country")})
    design_info = design.get("designInfo", {}) or {}
    masking = (design_info.get("maskingInfo") or {}).get("masking")

    return {
        "registry_id": ident.get("nctId", ""),
        "title": ident.get("briefTitle") or ident.get("officialTitle") or "",
        "official_title": ident.get("officialTitle", ""),
        "acronym": ident.get("acronym", ""),
        "org_study_id": (ident.get("orgStudyIdInfo") or {}).get("id", ""),
        "status": status.get("overallStatus", ""),
        "why_stopped": status.get("whyStopped", ""),
        "start_date": (status.get("startDateStruct") or {}).get("date"),
        "primary_completion_date": (status.get("primaryCompletionDateStruct") or {}).get("date"),
        "completion_date": (status.get("completionDateStruct") or {}).get("date"),
        "posted_date": (status.get("studyFirstPostDateStruct") or {}).get("date"),
        "event_date": (status.get("lastUpdatePostDateStruct") or {}).get("date"),
        "sponsor": sponsor.get("name", ""),
        "sponsor_class": sponsor.get("class", ""),
        "conditions": ps.get("conditionsModule", {}).get("conditions", []) or [],
        "interventions": [
            {
                "name": item.get("name", ""),
                "type": item.get("type", ""),
                "other_names": item.get("otherNames", []) or [],
            }
            for item in interventions
            if item.get("name")
        ],
        "enrollment": (design.get("enrollmentInfo") or {}).get("count"),
        "study_type": design.get("studyType", ""),
        "phases": design.get("phases", []) or [],
        "design": {
            "allocation": design_info.get("allocation"),
            "intervention_model": design_info.get("interventionModel"),
            "masking": masking,
            "arm_types": [g.get("type") for g in ps.get("armsInterventionsModule", {}).get("armGroups", []) or []],
        },
        "primary_outcome": " ".join(o.get("measure", "") for o in outcomes),
        "summary": ps.get("descriptionModule", {}).get("briefSummary", ""),
        "eligibility": eligibility.get("eligibilityCriteria", ""),
        "countries": countries,
        "source_url": f"https://clinicaltrials.gov/study/{ident.get('nctId', '')}",
    }
