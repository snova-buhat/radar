import csv, json, tempfile, unittest
from pathlib import Path
from radar.market_comparison import build_market_comparison


class MarketComparisonTests(unittest.TestCase):
    def test_missing_market_data_is_not_zero_and_non_small_molecules_excluded(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); d=root/"data/clean/slice"; d.mkdir(parents=True)
            fields=["modality","conditions","countries","molecule_name","molecule_id","source","registry_id"]
            with (d/"events.csv").open("w", newline="", encoding="utf-8") as f:
                w=csv.DictWriter(f, fieldnames=fields); w.writeheader()
                w.writerow(dict(modality="small_molecule",conditions="Lung cancer",countries="United States;Japan",molecule_name="SYN-1",molecule_id="SYN1",source="clinicaltrials_gov",registry_id="SYNTHETIC"))
                w.writerow(dict(modality="biologic",conditions="Lung cancer",countries="China",molecule_name="SYN-B",molecule_id="SYNB",source="clinicaltrials_gov",registry_id="SYNTHETIC-B"))
            inv=root/"data"/"source_inventory.json"; inv.write_text(json.dumps({"sources":[],"accessed_on":"2026-12-04"}))
            report=build_market_comparison("slice",root)
            self.assertEqual(len(report["rows"]),4)
            us=next(x for x in report["rows"] if x["country"]=="US")
            cn=next(x for x in report["rows"] if x["country"]=="CN")
            self.assertEqual(us["clinical_trial_site_count"],1)
            self.assertIsNone(cn["clinical_trial_site_count"])
            self.assertEqual(us["observed_price"],"missing")

    def test_repository_report_has_all_four_countries_and_explicit_limits(self):
        report=build_market_comparison()
        self.assertEqual({r["country"] for r in report["rows"]},{"US","JP","CN","RU"})
        self.assertEqual(report["status"],"partial_evidence_only")
        self.assertTrue(report["source_inventory"])


if __name__ == "__main__": unittest.main()
