import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.russian import RussianData  # noqa: E402


class RussianDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        src = Path(__file__).resolve().parent.parent / "data" / "russian"
        for name in ("epidemiology.json", "guidelines.json"):
            (self.tmp / name).write_text((src / name).read_text(encoding="utf-8"), encoding="utf-8")

    def test_missing_grls_is_unavailable_not_demo(self):
        ru = RussianData(self.tmp)
        statuses = {s["name"]: s["status"] for s in ru.status()}
        self.assertEqual(statuses["grls.json"], "unavailable")
        self.assertIsNone(ru.registered_options("oncology"))
        self.assertTrue(any("grls.json" in g for g in ru.gaps()))

    def test_does_not_create_files(self):
        before = sorted(p.name for p in self.tmp.iterdir())
        RussianData(self.tmp)
        after = sorted(p.name for p in self.tmp.iterdir())
        self.assertEqual(before, after)

    def test_real_epidemiology_values(self):
        ru = RussianData(self.tmp)
        epi = ru.epidemiology_for("prostate")
        self.assertEqual(epi["incidence_taken_on_register"]["value"], 59405)
        self.assertEqual(epi["stage_iv_share"]["value"], 0.181)
        self.assertEqual(epi["stage_iv_share"]["page"], 144)

    def test_guidelines_are_reference_only(self):
        ru = RussianData(self.tmp)
        guide = ru.guidelines_for("prostate")
        self.assertEqual(guide["minzdrav"]["status"], "reference_only")
        self.assertIsNone(guide["minzdrav"]["url"])

    def test_grls_filtering_by_indication_and_line(self):
        payload = {
            "_meta": {"kind": "grls_export", "source": "тест", "exported_at": "2026-12-01"},
            "drugs": [
                {
                    "inn": "олапариб", "trade_name": "Линпарза", "status": "registered",
                    "price_rub": 250000, "oms": True, "source_url": "https://example/1",
                    "indications": [{"area": "oncology", "condition": "prostate", "line": "post_arpi"}],
                },
                {
                    "inn": "энзалутамид", "trade_name": "Энзалутамид", "status": "registered",
                    "price_rub": 120000, "oms": True, "source_url": "https://example/2",
                    "indications": [{"area": "oncology", "condition": "prostate", "line": "first_line"}],
                },
                {
                    "inn": "снятый", "trade_name": "Снятый", "status": "withdrawn",
                    "price_rub": 1, "indications": [{"area": "oncology", "condition": "prostate"}],
                },
            ],
        }
        (self.tmp / "grls.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        ru = RussianData(self.tmp)
        options = ru.grls_alternatives("oncology", condition="prostate", line="post_arpi")
        self.assertEqual([o["inn"] for o in options], ["олапариб"])
        self.assertEqual(ru.registered_options("oncology", "prostate"), 2)
        first_line = ru.grls_alternatives("oncology", condition="prostate", line="first_line")
        self.assertEqual([o["inn"] for o in first_line], ["энзалутамид"])

    def test_no_indication_match_returns_empty(self):
        (self.tmp / "grls.json").write_text(
            json.dumps({"drugs": []}, ensure_ascii=False), encoding="utf-8"
        )
        ru = RussianData(self.tmp)
        self.assertEqual(ru.grls_alternatives("oncology", "prostate", "post_arpi"), [])
        self.assertEqual(ru.registered_options("oncology", "prostate"), 0)


if __name__ == "__main__":
    unittest.main()
