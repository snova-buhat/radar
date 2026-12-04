"""Evidence contract for molecule × indication × cohort × country × period comparisons.

This module validates imported facts only; it does not manufacture country estimates.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Optional
import csv
from pathlib import Path
from datetime import date
from urllib.parse import urlparse

COUNTRIES = {"US", "JP", "CN", "RU"}
STATUSES = {"official", "licensed", "derived", "assumption", "missing"}


@dataclass(frozen=True)
class CountryFact:
    country: str
    indication: str
    molecule_inn: str
    cohort: str
    period: str
    metric: str
    value: Optional[float]
    unit: str
    definition: str
    source_type: str
    source_url: Optional[str]
    publication_date: Optional[str]
    download_date: Optional[str]
    method: str
    status: str
    price_type: Optional[str] = None
    synthetic_test_data: bool = False

    def __post_init__(self):
        if self.country not in COUNTRIES:
            raise ValueError("country должен быть US, JP, CN или RU")
        if self.status not in STATUSES:
            raise ValueError("неизвестный статус источника")
        if self.status == "missing" and self.value is not None:
            raise ValueError("missing fact не может содержать значение")
        if self.status != "missing" and self.value is None:
            raise ValueError("факт со значением требует value")
        if self.status in {"official", "licensed"} and not self.source_url:
            raise ValueError("официальный/лицензионный факт требует source_url")
        if self.source_url and (urlparse(self.source_url).scheme != "https" or not urlparse(self.source_url).netloc):
            raise ValueError("source_url должен быть HTTPS URL")
        for field in ("publication_date", "download_date"):
            value=getattr(self,field)
            if value:
                try: date.fromisoformat(value[:10])
                except ValueError as exc: raise ValueError(f"{field} должен быть ISO датой") from exc
        if not all((self.indication, self.molecule_inn, self.cohort, self.period, self.metric, self.unit, self.definition, self.method)):
            raise ValueError("не заполнены измерения/определение факта")

    def as_dict(self):
        return asdict(self)


def source_coverage() -> dict:
    """Current repository coverage; registry presence is not market access evidence."""
    return {
        "US": {"clinical_trials": "partial_international_ctgov", "national_trials": "missing", "alternatives": "missing", "access": "missing", "prices": "missing"},
        "JP": {"clinical_trials": "partial_ctgov_sites_manual_jrct", "national_trials": "manual_import_only", "alternatives": "missing", "access": "missing", "prices": "missing"},
        "CN": {"clinical_trials": "partial_ctgov_sites_manual_registry", "national_trials": "manual_import_only", "alternatives": "missing", "access": "missing", "prices": "missing"},
        "RU": {"clinical_trials": "partial_ctgov_sites", "national_trials": "missing", "alternatives": "grls_export_missing_unless_supplied", "access": "missing", "prices": "missing"},
    }


def directly_comparable(a: CountryFact, b: CountryFact) -> bool:
    """Strict comparability gate for a raw metric pair; never converts units/currency."""
    keys = ("indication", "molecule_inn", "cohort", "period", "metric", "unit", "definition", "price_type")
    return all(getattr(a, key) == getattr(b, key) for key in keys) and a.value is not None and b.value is not None


def is_small_molecule_trial(record: dict) -> bool:
    """Fail closed: only explicit small-molecule modality is eligible for this comparison."""
    modality = str(record.get("modality") or record.get("intervention_type") or "").strip().lower()
    return modality in {"small_molecule", "small molecule", "drug_small_molecule"}


def trial_country_observation(record: dict, country: str) -> dict:
    """Keep registry country counts distinct from local authorization/access/manufacturing."""
    if country not in COUNTRIES:
        raise ValueError("unknown country")
    sites = {str(x).upper() for x in (record.get("countries") or [])}
    return {"country": country, "molecule_inn": record.get("molecule_inn"),
            "indication": record.get("indication"), "cohort": record.get("cohort"),
            "period": record.get("period"), "phase": record.get("phase"),
            "status": record.get("status"), "sponsor": record.get("sponsor"),
            "registry_id": record.get("registry_id"),
            "country_site_present": country in sites,
            "evidence_type": "international_trial_site" if country in sites else "registry_record",
            "local_authorization": "missing", "local_access": "missing", "local_manufacturing": "missing"}


def load_market_facts(path: Path) -> dict:
    """Load permitted market/evidence CSV without converting currencies or definitions."""
    required = ["country","indication","molecule_inn","cohort","period","metric","value","unit","definition","source_type","url","publication_date","download_date","method","status","price_type"]
    if not path.exists():
        return {"facts": [], "rejected": [], "status": "unavailable"}
    facts=[]; rejected=[]; seen=set()
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader=csv.DictReader(f)
        missing=set(required)-set(reader.fieldnames or [])
        if missing: return {"facts":[],"rejected":[{"row":1,"error":f"missing columns: {sorted(missing)}"}],"status":"invalid"}
        for n,row in enumerate(reader,2):
            try:
                d=CountryFact(country=row["country"].strip(), indication=row["indication"].strip(), molecule_inn=row["molecule_inn"].strip(),
                    cohort=row["cohort"].strip(), period=row["period"].strip(), metric=row["metric"].strip(),
                    value=float(row["value"]) if row["value"].strip() else None, unit=row["unit"].strip(), definition=row["definition"].strip(),
                    source_type=row["source_type"].strip(), source_url=row["url"].strip() or None,
                    publication_date=row["publication_date"].strip() or None, download_date=row["download_date"].strip() or None,
                    method=row["method"].strip(), status=row["status"].strip(), price_type=row["price_type"].strip() or None)
                key=(d.country,d.indication,d.molecule_inn,d.cohort,d.period,d.metric)
                if key in seen: raise ValueError("duplicate fact key")
                seen.add(key); facts.append(d.as_dict())
            except Exception as exc:
                rejected.append({"row":n,"error":str(exc)})
    status="invalid" if rejected else ("loaded" if facts else "empty")
    return {"facts":facts,"rejected":rejected,"status":status}
