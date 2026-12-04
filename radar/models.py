"""Доменные модели радара.

Ключевое требование кейса к проверяемости: дата события, дата публикации
и дата загрузки хранятся раздельно и не смешиваются.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timezone
from typing import Any, Optional


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def stable_id(*parts: str) -> str:
    raw = "|".join(parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class SourceStatus:
    """Статус источника на момент запуска. Используется в отчёте и в интерфейсе."""

    source: str
    geography: str
    status: str  # live | cache | manual_export | unavailable
    records: int = 0
    fetched_at: Optional[str] = None
    note: str = ""
    url: str = ""
    rejected_records: int = 0
    coverage_type: str = "registry_records"
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Event:
    """Одно событие реестра: запись исследования в конкретном срезе."""

    event_id: str
    source: str
    registry_id: str
    molecule_id: str
    molecule_name: str
    molecule_aliases: list[str]
    title: str
    therapeutic_area: str
    modality: str
    phase: str
    status: str
    sponsor: str
    sponsor_class: str
    conditions: list[str]
    countries: list[str]
    enrollment: Optional[int]
    start_date: Optional[str]
    primary_completion_date: Optional[str]
    # Три разные даты — не взаимозаменяемы.
    event_date: Optional[str]  # дата последнего обновления записи в реестре
    posted_date: Optional[str]  # дата первой публикации записи
    retrieved_at: str  # когда радар фактически скачал запись
    source_url: str
    provenance: str  # live | cache | manual_export
    extraction: dict[str, Any] = field(default_factory=dict)
    raw_ref: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Molecule:
    """Агрегат по молекуле: все события, сведённые после дедупликации."""

    molecule_id: str
    display_name: str
    aliases: list[str]
    therapeutic_area: str
    modality: str
    max_phase: str
    n_events: int
    n_trials_by_country: dict[str, int]
    sponsors: list[str]
    sponsor_classes: list[str]
    conditions: list[str]
    first_event_date: Optional[str]
    last_event_date: Optional[str]
    statuses: dict[str, int]
    delta: dict[str, Any] = field(default_factory=dict)
    score: Optional[float] = None
    score_breakdown: dict[str, Any] = field(default_factory=dict)
    data_gaps: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


AREA_LABELS = {
    "oncology": "Онкология",
    "cardiology": "Кардиология",
    "endocrinology": "Эндокринология",
    "immunology": "Иммунология",
    "neurology": "Неврология",
    "infectious": "Инфекционные болезни",
    "respiratory": "Пульмонология",
    "gastroenterology": "Гастроэнтерология",
    "nephrology": "Нефрология",
    "ophthalmology": "Офтальмология",
    "dermatology": "Дерматология",
    "hematology": "Гематология",
    "rheumatology": "Ревматология",
    "psychiatry": "Психиатрия",
    "urology": "Урология",
    "gynecology": "Гинекология",
    "musculoskeletal": "Опорно-двигательный аппарат",
    "rare_genetic": "Редкие генетические заболевания",
    "other": "Прочее / не классифицировано",
}

MODALITY_LABELS = {
    "small_molecule": "Малая молекула",
    "biologic": "Биопрепарат (антитело/белок)",
    "cell_therapy": "Клеточная терапия",
    "gene_therapy": "Генная терапия",
    "vaccine": "Вакцина",
    "oligonucleotide": "Олигонуклеотид",
    "device": "Медицинское изделие",
    "other": "Прочее",
}

PHASE_LABELS = {
    "e1": "Early I",
    "1": "I",
    "1/2": "I/II",
    "2": "II",
    "2/3": "II/III",
    "3": "III",
    "4": "IV",
    "n/a": "не указана",
}

STATUS_LABELS = {
    "RECRUITING": "Набор",
    "NOT_YET_RECRUITING": "Набор не начат",
    "ACTIVE_NOT_RECRUITING": "Идёт, набор закрыт",
    "ENROLLING_BY_INVITATION": "Набор по приглашению",
    "COMPLETED": "Завершено",
    "TERMINATED": "Остановлено",
    "SUSPENDED": "Приостановлено",
    "WITHDRAWN": "Отозвано",
    "UNKNOWN": "Неизвестно",
}


@dataclass
class SliceMeta:
    slice_id: str
    label: str
    cutoff: str
    built_at: str
    window_start: str
    window_end: str
    sources: list[SourceStatus]
    counts: dict[str, int]
    raw_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "sources": [s.to_dict() for s in self.sources],
        }


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, default=str)


def parse_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None
