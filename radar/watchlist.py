"""Подписки на молекулы и локальные уведомления.

Аналог подписки на канал: пользователь выбирает молекулу, радар запоминает её
состояние и при следующем обновлении срезов формирует уведомления об изменениях.
Доставка — локальный inbox; опционально webhook, если задан RADAR_WEBHOOK_URL.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from . import ondemand
from .config import DATA, OUT

WATCHLIST = DATA / "watchlist.json"
NOTIFICATIONS = OUT / "notifications.json"
MILESTONES = DATA / "milestones.json"


def _load(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def _save(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load() -> dict[str, Any]:
    payload = _load(WATCHLIST, {"subscriptions": []})
    payload.setdefault("subscriptions", [])
    return payload


def notifications() -> dict[str, Any]:
    payload = _load(NOTIFICATIONS, {"items": [], "unread": 0})
    payload.setdefault("items", [])
    payload["unread"] = sum(1 for item in payload["items"] if not item.get("read"))
    return payload


def unread_count() -> int:
    return int(notifications().get("unread") or 0)


def _snapshot(events: list) -> dict[str, Any]:
    return {
        event.registry_id: {
            "phase": event.phase,
            "status": event.status,
            "countries": sorted(event.countries or []),
        }
        for event in events
    }


def subscribe(molecule_id: str, name: str | None = None) -> dict[str, Any]:
    data = load()
    existing = next((s for s in data["subscriptions"] if s["molecule_id"] == molecule_id), None)
    if existing:
        return existing
    row = ondemand.find(molecule_id)
    if row is None:
        raise KeyError(f"Молекула {molecule_id} не найдена в каталоге")
    events = ondemand.events_for(molecule_id)
    dates = [event.event_date for event in events if event.event_date]
    item = {
        "molecule_id": molecule_id,
        "name": name or row.get("display_name"),
        "area": row.get("therapeutic_area"),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "last_checked": max(dates) if dates else date.today().isoformat(),
        "snapshot": _snapshot(events),
        "channels": {"inbox": True},
    }
    data["subscriptions"].append(item)
    _save(WATCHLIST, data)
    return item


def unsubscribe(molecule_id: str) -> bool:
    data = load()
    before = len(data["subscriptions"])
    data["subscriptions"] = [s for s in data["subscriptions"] if s["molecule_id"] != molecule_id]
    _save(WATCHLIST, data)
    return len(data["subscriptions"]) != before


def _milestones(molecule_id: str) -> list[dict[str, Any]]:
    raw = _load(MILESTONES, [])
    if isinstance(raw, dict):
        raw = raw.get("items", [])
    return [item for item in raw if item.get("molecule_id") == molecule_id]


def _notify(items: list[dict[str, Any]], *, molecule_id: str, name: str, kind: str,
            title: str, detail: str, event_date: str | None, source_url: str = "") -> None:
    key = f"{molecule_id}:{kind}:{title}:{event_date or ''}"
    if any(item["id"] == key for item in items):
        return
    items.append(
        {
            "id": key,
            "molecule_id": molecule_id,
            "molecule": name,
            "kind": kind,
            "title": title,
            "detail": detail,
            "date": event_date,
            "source_url": source_url,
            "read": False,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
    )


def refresh() -> dict[str, Any]:
    """Сравнивает текущее состояние подписок со снимком и создаёт уведомления."""
    data = load()
    store = notifications()
    items = store["items"]

    for sub in data["subscriptions"]:
        mid = sub["molecule_id"]
        name = sub.get("name") or mid
        try:
            events = ondemand.events_for(mid)
        except Exception:  # noqa: BLE001 - подписка не должна ронять обновление
            continue
        snapshot = sub.get("snapshot") or {}
        last_checked = sub.get("last_checked") or "1970-01-01"

        for event in events:
            previous = snapshot.get(event.registry_id)
            if previous is None:
                if (event.event_date or "") >= last_checked:
                    _notify(items, molecule_id=mid, name=name, kind="new_trial",
                            title=f"Новое исследование {event.registry_id}",
                            detail=f"{event.title} · фаза {event.phase} · {event.status}",
                            event_date=event.event_date, source_url=event.source_url)
                continue
            if previous.get("phase") != event.phase:
                _notify(items, molecule_id=mid, name=name, kind="phase_change",
                        title=f"Фаза изменилась: {previous.get('phase')} → {event.phase}",
                        detail=f"{event.registry_id}: {event.title}",
                        event_date=event.event_date, source_url=event.source_url)
            if previous.get("status") != event.status:
                _notify(items, molecule_id=mid, name=name, kind="status_change",
                        title=f"Статус изменился: {previous.get('status')} → {event.status}",
                        detail=f"{event.registry_id}: {event.title}",
                        event_date=event.event_date, source_url=event.source_url)
            new_countries = set(event.countries or []) - set(previous.get("countries") or [])
            if new_countries:
                _notify(items, molecule_id=mid, name=name, kind="new_country",
                        title="Новые страны проведения: " + ", ".join(sorted(new_countries)),
                        detail=f"{event.registry_id}",
                        event_date=event.event_date, source_url=event.source_url)

        for milestone in _milestones(mid):
            if (milestone.get("date") or "") <= last_checked:
                continue
            _notify(items, molecule_id=mid, name=name, kind=milestone.get("type", "milestone"),
                    title=milestone.get("title") or "Событие жизненного цикла",
                    detail=milestone.get("detail") or milestone.get("site") or "",
                    event_date=milestone.get("date"), source_url=milestone.get("source_url", ""))

        sub["snapshot"] = _snapshot(events)
        dates = [event.event_date for event in events if event.event_date]
        sub["last_checked"] = max(dates) if dates else last_checked

    items = sorted(items, key=lambda item: (item.get("date") or "", item.get("created_at") or ""), reverse=True)[:300]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "unread": sum(1 for item in items if not item.get("read")),
        "items": items,
    }
    _save(NOTIFICATIONS, payload)
    _save(WATCHLIST, data)

    new_items = [item for item in items if not item.get("read")]
    url = os.environ.get("RADAR_WEBHOOK_URL")
    if url and new_items:
        try:
            import requests

            requests.post(url, json={"source": "radar", "items": new_items[:20]}, timeout=5)
        except Exception:  # noqa: BLE001 - доставка не должна ломать расчёт
            pass
    return payload


def mark_read(item_id: str | None = None) -> dict[str, Any]:
    payload = notifications()
    for item in payload["items"]:
        if item_id is None or item.get("id") == item_id:
            item["read"] = True
    payload["unread"] = sum(1 for item in payload["items"] if not item.get("read"))
    _save(NOTIFICATIONS, payload)
    return payload
