import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from radar.sources.jrct import MANUAL_SCHEMA, OPTIONAL_SCHEMA, _read_manual
from radar.sources.base import SourceResult


def synthetic_row(**updates):
    row = dict(registry_id="jRCT2031240001", title="Synthetic test study", molecule_name="SYN-001",
               other_names="SYN001", phase="2", status="RECRUITING", sponsor="Synthetic sponsor",
               conditions="Synthetic condition", countries="Japan", start_date="2025-01-01",
               event_date="2025-02-01", url="https://jrct.mhlw.go.jp/en-latest-detail/jRCT2031240001",
               posted_date="2024-12-01", country_site="Japan", source_downloaded_at="2025-02-02",
               molecule_aliases_confirmed="SYN-001", source_type="synthetic_test_data")
    row.update(updates)
    return row


class ManualSourceTests(unittest.TestCase):
    def write_csv(self, path, rows, headers=None):
        headers = headers or MANUAL_SCHEMA + OPTIONAL_SCHEMA + ["source_type"]
        with path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)

    def test_nonempty_and_empty_import_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "jp_export.csv"
            self.write_csv(p, [synthetic_row()])
            with patch("radar.sources.jrct.MANUAL", Path(tmp)):
                r = _read_manual(p.name, "jrct", "JP")
            self.assertEqual(r.status, "loaded")
            self.assertEqual(len(r.records), 1)
            self.assertEqual(r.records[0]["registry_id"], "jRCT2031240001")
            self.write_csv(p, [])
            with patch("radar.sources.jrct.MANUAL", Path(tmp)):
                empty = _read_manual(p.name, "jrct", "JP")
            self.assertEqual(empty.status, "empty")

    def test_bad_row_rejected_with_line_reason_dates_and_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "jp_export.csv"
            self.write_csv(p, [synthetic_row(event_date="31/02/2025"), synthetic_row(registry_id="bad")])
            with patch("radar.sources.jrct.MANUAL", Path(tmp)):
                r = _read_manual(p.name, "jrct", "JP")
            self.assertEqual(r.rejected_records, 2)
            self.assertIn("строка 2", r.errors[0])
            self.assertEqual(r.status, "invalid")

    def test_duplicate_ids_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "jp_export.csv"
            self.write_csv(p, [synthetic_row(), synthetic_row()])
            with patch("radar.sources.jrct.MANUAL", Path(tmp)):
                r = _read_manual(p.name, "jrct", "JP")
            self.assertEqual(len(r.records), 1)
            self.assertEqual(r.rejected_records, 1)
            self.assertIn("повторный", r.errors[0])

    def test_missing_required_header_is_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "jp_export.csv"
            self.write_csv(p, [], headers=["registry_id", "title"])
            with patch("radar.sources.jrct.MANUAL", Path(tmp)):
                r = _read_manual(p.name, "jrct", "JP")
            self.assertEqual(r.status, "invalid")
            self.assertIn("Отсутствуют обязательные колонки", r.note)

    def test_source_status_report_has_separate_load_reject_and_coverage_fields(self):
        status = SourceResult("jrct", "JP", "invalid", records=[], rejected_records=2,
                              errors=["row 4: invalid date"], coverage_type="national_registry_manual_export").to_status().to_dict()
        self.assertEqual(status["status"], "invalid")
        self.assertEqual(status["records"], 0)
        self.assertEqual(status["rejected_records"], 2)
        self.assertEqual(status["coverage_type"], "national_registry_manual_export")


if __name__ == "__main__":
    unittest.main()

def test_unknown_site_country_is_preserved_as_unknown(tmp_path):
    """synthetic_test_data: registry country must not fill site country."""
    p=tmp_path/'jp_export.csv'
    row=synthetic_row(countries='',country_site='')
    with p.open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=MANUAL_SCHEMA+OPTIONAL_SCHEMA+['source_type'])
        writer.writeheader();writer.writerow(row)
    with patch('radar.sources.jrct.MANUAL',tmp_path):
        result=_read_manual(p.name,'jrct','JP')
    assert result.status=='loaded'
    assert result.records[0]['countries']==[]
