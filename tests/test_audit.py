import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from radar.audit import (  # noqa: E402
    audit_duplicates,
    audit_overlaps,
    run_audit,
    save_audit,
)


def event(rid, mol, biomarkers=None, lines=None, endpoints=None, **over):
    data = {
        "source": "clinicaltrials_gov",
        "registry_id": rid,
        "molecule_id": mol,
        "event_date": "2026-01-01",
        "source_url": f"https://example/{rid}",
        "countries": ["United States"],
        "enrollment": 100,
        "extraction": {
            "biomarkers": biomarkers or [],
            "line_of_therapy": lines or [],
            "endpoints": endpoints or ["progression_free"],
        },
    }
    data.update(over)
    return data


def molecule(mid, name, area="oncology", phase="2"):
    return {
        "molecule_id": mid,
        "display_name": name,
        "therapeutic_area": area,
        "max_phase": phase,
        "conditions": ["prostate cancer"],
        "n_events": 1,
    }


class AuditTests(unittest.TestCase):
    def test_event_duplicates(self):
        events = [event("N1", "m1"), event("N1", "m1")]
        out = audit_duplicates(events, [])
        self.assertEqual(out["event_level"]["count"], 1)

    def test_molecule_duplicates_by_normalized_name(self):
        molecules = [molecule("m1", "Olaparib"), molecule("m2", "olaparib 150 mg")]
        out = audit_duplicates([], molecules)
        self.assertEqual(out["molecule_level"]["count"], 1)

    def test_missing_fields_counted(self):
        audit = run_audit([event("N1", "m1", countries=[], enrollment=None)], [molecule("m1", "X")])
        self.assertEqual(audit["missing"]["events"]["countries"]["count"], 1)
        self.assertEqual(audit["missing"]["events"]["enrollment"]["count"], 1)

    def test_endpoints_unspecified_counts_as_missing(self):
        audit = run_audit([event("N1", "m1", endpoints=["unspecified"])], [molecule("m1", "X")])
        self.assertEqual(audit["missing"]["events"]["endpoints"]["count"], 1)

    def test_overlap_uses_biomarker_groups(self):
        molecules = [molecule("m1", "A"), molecule("m2", "B")]
        by_mol = {
            "m1": [event("N1", "m1", ["BRCA2"], ["post_arpi"])],
            "m2": [event("N2", "m2", ["BRCA1"], ["post_arpi"])],
        }
        overlaps = audit_overlaps(molecules, by_mol)
        self.assertEqual(len(overlaps), 1)
        self.assertEqual(overlaps[0]["biomarker_jaccard"], 1.0)
        self.assertIn("post_arpi", overlaps[0]["shared_lines"])

    def test_no_overlap_for_different_areas(self):
        molecules = [molecule("m1", "A"), molecule("m2", "B", area="cardiology")]
        by_mol = {
            "m1": [event("N1", "m1", ["BRCA2"], ["post_arpi"])],
            "m2": [event("N2", "m2", ["BRCA1"], ["post_arpi"])],
        }
        self.assertEqual(audit_overlaps(molecules, by_mol), [])

    def test_save_writes_reports_and_merges_run_report(self):
        tmp = Path(tempfile.mkdtemp())
        run_report = tmp / "run_report.json"
        run_report.write_text(json.dumps({"generated_at": "x", "slices": []}), encoding="utf-8")
        audit = run_audit([event("N1", "m1")], [molecule("m1", "X")])
        paths = save_audit(audit, tmp, run_report)
        self.assertTrue(paths["json"].exists())
        self.assertTrue(paths["markdown"].exists())
        merged = json.loads(run_report.read_text(encoding="utf-8"))
        self.assertEqual(merged["generated_at"], "x")
        self.assertIn("quality_audit", merged)
        self.assertNotEqual(merged["quality_audit"]["generated_at"], "2026-11-29")

    def test_checks_pass_on_clean_data(self):
        audit = run_audit([event("N1", "m1")], [molecule("m1", "X")])
        self.assertTrue(audit["checks"]["event_duplicates_zero"])
        self.assertTrue(audit["checks"]["event_date_complete"])


if __name__ == "__main__":
    unittest.main()
