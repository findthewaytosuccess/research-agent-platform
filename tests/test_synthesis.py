import unittest
from reproproof.synthesis import validate_synthesis, synthesize


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        self.hits = [{"chunk_id": "a", "document_id": "p1", "access_level": "abstract",
                      "text": "Controlled thermal experiments found a measurable temperature dependence."},
                     {"chunk_id": "b", "document_id": "p2", "access_level": "fulltext",
                      "text": "The comparison used independent sample batches and reported calibration uncertainty."}]

    def payload(self):
        return {"claims": [{"statement": "文献讨论温度依赖。", "evidence": [
            {"chunk_id": "a", "quote": "found a measurable temperature dependence"}]}],
            "comparisons": [], "hypotheses": [], "gaps": ["缺少共同条件下的对照。"]}

    def test_quotes_must_be_exact_and_retrieved(self):
        self.assertEqual(len(validate_synthesis(self.payload(), self.hits)["claims"]), 1)
        for key, value in [("quote", "invented measurement number"), ("chunk_id", "unseen")]:
            payload = self.payload()
            payload["claims"][0]["evidence"][0][key] = value
            with self.assertRaises(ValueError):
                validate_synthesis(payload, self.hits)

    def test_comparison_requires_distinct_papers(self):
        payload = self.payload()
        payload["comparisons"] = payload["claims"]
        with self.assertRaises(ValueError):
            validate_synthesis(payload, self.hits)
        payload["comparisons"][0]["evidence"].append({"chunk_id": "b", "quote": "independent sample batches"})
        self.assertEqual(len(validate_synthesis(payload, self.hits)["comparisons"]), 1)

    def test_metadata_cannot_be_promoted_and_offline_is_labelled(self):
        self.hits[0]["access_level"] = "metadata"
        with self.assertRaises(ValueError):
            validate_synthesis(self.payload(), self.hits)
        result = synthesize("thermal", self.hits[1:], "offline")
        self.assertEqual(result["mode"], "offline_extracts")
        self.assertEqual(result["comparisons"], [])
