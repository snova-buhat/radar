import unittest
import tempfile, csv
from pathlib import Path

from radar.country_comparison import CountryFact, directly_comparable, source_coverage, is_small_molecule_trial, trial_country_observation, load_market_facts


class CountryComparisonTests(unittest.TestCase):
    def fact(self, **kw):
        values = dict(country="US", indication="NSCLC", molecule_inn="example", cohort="2L biomarker+",
                      period="2025", metric="eligible_patients", value=10, unit="people", definition="annual incident",
                      source_type="registry", source_url="https://example.org", publication_date="2025-01-01",
                      download_date="2025-02-01", method="manual", status="official")
        values.update(kw)
        return CountryFact(**values)

    def test_synthetic_test_data_fact_is_explicitly_marked(self):
        f = self.fact(country="RU", status="assumption", source_url=None, synthetic_test_data=True)
        self.assertTrue(f.as_dict()["synthetic_test_data"])

    def test_missing_value_and_official_provenance_are_validated(self):
        with self.assertRaises(ValueError):
            self.fact(status="missing", value=1)
        with self.assertRaises(ValueError):
            self.fact(source_url=None)

    def test_comparability_requires_same_population_period_unit_and_definition(self):
        a = self.fact()
        self.assertTrue(directly_comparable(a, self.fact(country="JP")))
        self.assertFalse(directly_comparable(a, self.fact(country="JP", unit="patients/year")))
        self.assertFalse(directly_comparable(a, self.fact(country="JP", cohort="all stages")))

    def test_coverage_does_not_claim_market_access_or_prices(self):
        c = source_coverage()
        self.assertEqual(set(c), {"US", "JP", "CN", "RU"})
        self.assertTrue(all(row["prices"] == "missing" for row in c.values()))

    def test_only_explicit_small_molecule_modality_is_in_scope(self):
        self.assertTrue(is_small_molecule_trial({"modality": "small_molecule"}))
        self.assertFalse(is_small_molecule_trial({"modality": "biologic"}))
        self.assertFalse(is_small_molecule_trial({"modality": None}))

    def test_trial_site_does_not_imply_local_market_status(self):
        obs = trial_country_observation({"countries": ["JP"], "phase": "2"}, "JP")
        self.assertTrue(obs["country_site_present"])
        self.assertEqual(obs["evidence_type"], "international_trial_site")
        self.assertEqual(obs["local_authorization"], "missing")

    def test_market_facts_import_rejects_duplicate_and_bad_date(self):
        fields=["country","indication","molecule_inn","cohort","period","metric","value","unit","definition","source_type","url","publication_date","download_date","method","status","price_type"]
        row=dict(country="JP",indication="NSCLC",molecule_inn="SYN",cohort="2L",period="2025",metric="price",value="10",unit="JPY/pack",definition="list",source_type="government",url="https://example.jp/data",publication_date="2025-01-01",download_date="2025-02-01",method="manual",status="official",price_type="reimbursement")
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"facts.csv"
            with p.open("w",newline="",encoding="utf-8") as f:
                w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerow(row);w.writerow(row);w.writerow(dict(row,metric="bad",publication_date="2025-99-99"))
            result=load_market_facts(p)
        self.assertEqual(len(result["facts"]),1)
        self.assertEqual(result["status"],"invalid")
        self.assertEqual(len(result["rejected"]),2)


if __name__ == "__main__":
    unittest.main()
