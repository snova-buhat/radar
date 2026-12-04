import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar import card, ondemand  # noqa: E402


class CatalogTests(unittest.TestCase):
    def test_search_covers_catalog_not_only_feed(self):
        rows = ondemand.search("olaparib")
        names = {row["display_name"] for row in rows}
        self.assertIn("Olaparib", names)
        self.assertTrue(all(r['modality']=='small_molecule' for r in rows))
        # Coverage is catalog-wide; do not require ambiguous combination aliases in results.
        import json
        from radar.config import OUT
        feed_ids={r['molecule_id'] for r in json.loads((OUT/'feed.json').read_text())}
        self.assertTrue(any(r['molecule_id'] not in feed_ids for r in rows))

    def test_exact_name_ranks_first(self):
        rows = ondemand.search("olaparib")
        self.assertEqual(rows[0]["display_name"], "Olaparib")

    def test_search_by_condition(self):
        rows = ondemand.search("prostate")
        self.assertTrue(rows)

    def test_dossier_on_demand_for_molecule_outside_feed(self):
        row = next(r for r in ondemand.search("olaparib") if r["display_name"] == "Olaparib")
        dossier = ondemand.dossier(row["molecule_id"])
        self.assertEqual(dossier["name"], "Olaparib")
        self.assertTrue(dossier["trials"])
        self.assertTrue(dossier["market"])


class CardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        row = next(r for r in ondemand.search("olaparib") if r["display_name"] == "Olaparib")
        cls.dossier = ondemand.dossier(row["molecule_id"])
        cls.card = card.build_card(cls.dossier)

    def test_card_has_all_blocks(self):
        rows = sum(len(section["rows"]) for section in self.card["sections"])
        self.assertEqual(rows, 18)
        self.assertEqual(self.card["conclusion_title"], "17. Итоговое заключение")
        self.assertTrue(self.card["conclusion"])

    def test_xlsx_is_valid_zip(self):
        payload = card.render_xlsx(self.card)
        self.assertEqual(payload[:2], b"PK")
        self.assertGreater(len(payload), 3000)

    def test_pdf_starts_with_header(self):
        payload = card.render_pdf(self.card)
        self.assertEqual(payload[:5], b"%PDF-")
        self.assertGreater(len(payload), 5000)

    def test_missing_market_is_explicit(self):
        dossier = dict(self.dossier)
        dossier["market"] = {"ok": False}
        built = card.build_card(dossier)
        values = [row["value"] for section in built["sections"] for row in section["rows"]]
        self.assertIn("нет данных", values)


if __name__ == "__main__":
    unittest.main()
