import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.adapters import table_summary
from reproproof.catalog import normalize
from reproproof.engine import run_case, replay
from reproproof.research import investigate, make_corpus


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class WorkbenchTests(unittest.TestCase):
    def test_two_sources_keep_original_line_numbers(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root/"one.md", root/"two.txt"
            a.write_text("line one\n\nmeasurement uncertainty\n", encoding="utf8")
            b.write_text("uncertainty in calibration", encoding="utf8")
            result = investigate("uncertainty", [a,b], "offline", root)
            destination = Path(result["study_dir"])
            metadata = json.loads((destination/"sources.json").read_text(encoding="utf8"))
            self.assertEqual([row["label"] for row in metadata["line_map"]], ["S1:L1","S1:L3","S2:L1"])
            report = (destination/"research.md").read_text(encoding="utf8")
            self.assertIn("S1:L3", report)
            self.assertIn("S2:L1", report)
            self.assertEqual(result["status"], "pending_verification")

    def test_metadata_is_not_fulltext(self):
        items = [{"DOI":"10.1234/one", "title":["Paper"], "published":{"date-parts":[[2020]]}}]*2
        records = normalize({"message":{"items":items}})
        self.assertEqual(len(records), 1)
        with TemporaryDirectory() as tmp, patch("reproproof.catalog.search", return_value=records):
            data = investigate("Paper", [], "offline", Path(tmp), discovery_query="paper")
            out = Path(data["study_dir"])
            self.assertIn("出版元数据",(out/"discovered-papers.md").read_text(encoding="utf8"))
            self.assertEqual(data["status"], "pending_verification")

    def test_general_question_survives_independently_verified_subclaim(self):
        with TemporaryDirectory() as tmp:
            case = EXAMPLES/"table/mean.json"
            run = investigate("材料导热率", [EXAMPLES/"open_question/field_note.md"], "offline", Path(tmp), cases=[case])
            self.assertEqual(run["status"], "pending_verification")
            self.assertTrue(run["subclaims"][0]["verification_recomputed"])
            self.assertEqual(run["subclaims"][0]["status"], "supported")

    def test_csv_redetects_bad_observation(self):
        ex = EXAMPLES/"table"
        protocol = json.loads((ex/"mean.json").read_text(encoding="utf-8"))
        obs = table_summary.produce({"table":ex/"measurements.csv"},protocol["parameters"])
        self.assertAlmostEqual(obs["value"],2.2)
        obs["value"] = 0
        result = table_summary.verify({"table":ex/"measurements.csv"},protocol["parameters"],protocol["claim"],obs)
        self.assertEqual(result["status"],"mismatch")

    def test_evidence_change_breaks_replay(self):
        with TemporaryDirectory() as tmp:
            run = run_case(EXAMPLES/"table/mean.json", Path(tmp))
            bundle = Path(run["run_dir"])
            (bundle/"observation.json").write_text('{"value":0}',encoding="utf8")
            self.assertEqual(replay(bundle)["status"],"integrity_error")


if __name__=="__main__":
    unittest.main()
