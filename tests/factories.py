"""Фабрики исключительно синтетических тестовых объектов (synthetic_test_data)."""

from __future__ import annotations

from typing import Any

from radar.models import Event, Molecule

SYNTHETIC_TEST_DATA = True


def make_event(**over: Any) -> Event:
    data = dict(
        event_id="clinicaltrials_gov:NCT00000001:2026-01-01",
        source="clinicaltrials_gov",
        registry_id="NCT00000001",
        molecule_id="mol_test",
        molecule_name="Testmab",
        molecule_aliases=["testmab", "ab-1234"],
        title="A Phase 2 study of Testmab",
        therapeutic_area="oncology",
        modality="biologic",
        phase="2",
        status="RECRUITING",
        sponsor="Acme Pharma",
        sponsor_class="INDUSTRY",
        conditions=["Non-small cell lung cancer"],
        countries=["United States"],
        enrollment=120,
        start_date="2025-08-01",
        primary_completion_date="2027-01-01",
        event_date="2026-01-01",
        posted_date="2025-08-02",
        retrieved_at="2026-11-29T00:00:00+00:00",
        source_url="https://clinicaltrials.gov/study/NCT00000001",
        provenance="live",
        extraction={
            "synthetic_test_data": True,
            "biomarkers": ["EGFR"],
            "endpoints": ["overall_survival"],
            "line_of_therapy": ["second_line"],
            "design_flags": {"randomized": True, "blinded": True, "active_comparator": False},
            "fields_present": {"endpoints": True, "eligibility": True},
            "comparators": ["Docetaxel"],
        },
    )
    data.update(over)
    return Event(**data)


def make_molecule(**over: Any) -> Molecule:
    data = dict(
        molecule_id="mol_test",
        display_name="Testmab",
        aliases=["testmab", "ab-1234"],
        therapeutic_area="oncology",
        modality="biologic",
        max_phase="2",
        n_events=1,
        n_trials_by_country={"United States": 1},
        sponsors=["Acme Pharma"],
        sponsor_classes=["INDUSTRY"],
        conditions=["Non-small cell lung cancer"],
        first_event_date="2026-01-01",
        last_event_date="2026-01-01",
        statuses={"RECRUITING": 1},
        events=["NCT00000001"],
    )
    data.update(over)
    return Molecule(**data)
