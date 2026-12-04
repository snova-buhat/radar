import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar import watchlist  # noqa: E402


def event(rid="NCT1", phase="2", status="RECRUITING", countries=None, date="2026-11-01"):
    return SimpleNamespace(
        registry_id=rid,
        phase=phase,
        status=status,
        countries=countries or ["United States"],
        event_date=date,
        title=f"Study {rid}",
        source_url=f"https://example/{rid}",
    )


class WatchlistTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.watch_path = self.tmp / "watchlist.json"
        self.notif_path = self.tmp / "notifications.json"
        self.milestones = self.tmp / "milestones.json"
        self.patches = [
            patch.object(watchlist, "WATCHLIST", self.watch_path),
            patch.object(watchlist, "NOTIFICATIONS", self.notif_path),
            patch.object(watchlist, "MILESTONES", self.milestones),
            patch.object(watchlist.ondemand, "find", return_value={"display_name": "Testmol",
                                                                  "therapeutic_area": "oncology"}),
        ]
        for item in self.patches:
            item.start()
        self.events = [event()]

    def tearDown(self):
        for item in self.patches:
            item.stop()

    def _subscribe(self):
        with patch.object(watchlist.ondemand, "events_for", return_value=self.events):
            return watchlist.subscribe("mol_test")

    def test_subscribe_records_baseline_without_flood(self):
        self._subscribe()
        with patch.object(watchlist.ondemand, "events_for", return_value=self.events):
            payload = watchlist.refresh()
        self.assertEqual(payload["unread"], 0)
        self.assertEqual(len(watchlist.load()["subscriptions"]), 1)

    def test_phase_change_creates_notification(self):
        self._subscribe()
        changed = [event(phase="3")]
        with patch.object(watchlist.ondemand, "events_for", return_value=changed):
            payload = watchlist.refresh()
        kinds = {item["kind"] for item in payload["items"]}
        self.assertIn("phase_change", kinds)
        self.assertEqual(payload["unread"], 1)

    def test_status_and_country_changes(self):
        self._subscribe()
        changed = [event(status="TERMINATED", countries=["United States", "Japan"])]
        with patch.object(watchlist.ondemand, "events_for", return_value=changed):
            payload = watchlist.refresh()
        kinds = {item["kind"] for item in payload["items"]}
        self.assertIn("status_change", kinds)
        self.assertIn("new_country", kinds)

    def test_manual_milestone_is_notified(self):
        self._subscribe()
        self.milestones.write_text(json.dumps([{
            "molecule_id": "mol_test", "date": "2026-12-01", "type": "production",
            "title": "Запуск производства", "site": "Площадка X", "source_url": "https://example"
        }]), encoding="utf-8")
        with patch.object(watchlist.ondemand, "events_for", return_value=self.events):
            payload = watchlist.refresh()
        kinds = {item["kind"] for item in payload["items"]}
        self.assertIn("production", kinds)

    def test_unsubscribe_and_mark_read(self):
        self._subscribe()
        changed = [event(phase="3")]
        with patch.object(watchlist.ondemand, "events_for", return_value=changed):
            watchlist.refresh()
        item = watchlist.notifications()["items"][0]
        watchlist.mark_read(item["id"])
        self.assertEqual(watchlist.unread_count(), 0)
        self.assertTrue(watchlist.unsubscribe("mol_test"))
        self.assertEqual(watchlist.load()["subscriptions"], [])


if __name__ == "__main__":
    unittest.main()
