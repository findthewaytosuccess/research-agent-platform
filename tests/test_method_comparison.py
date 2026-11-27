"""Method comparisons must keep each paper bound to its own complete evidence."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from reproproof.method_comparison import (
    excerpt_comparison,
    method_sources,
    review_methods,
    review_registered_methods,
)
from reproproof.project_tasks import review_outcome
from reproproof.synthesis import synthesize

QUESTION = "比较两篇论文的研究方法与证据，还需要核对哪些实验条件？"


def corpus():
    hits = []
    for title, text in (
        (
            "River gauge observations",
            "We measured river discharge with calibrated gauges at the outlet.",
        ),
        (
            "Hydrology model",
            "We used a rainfall-runoff model to estimate river discharge in the catchment.",
        ),
    ):
        n = len(hits) + 1
        hits.append(
            dict(
                title=title,
                chunk_id=f"ch{n}",
                document_id=f"p{n}",
                char_start=0,
                content_sha256=f"hash{n}",
                version_id=f"v{n}",
                text=text,
                access_level="abstract",
            )
        )
    return hits


class MethodTests(unittest.TestCase):
    def test_offsets_exclude_cut_negations_abbreviations_and_metadata(self):
        a, b = corpus()
        text = "a reduction of 20%. We used a calibrated gauge, e.g. the outlet gauge, during sampling. We found a drop of 2."
        records = [
            {**a, "text": text, "char_start": 12, "ends_mid_token": True},
            b,
            {**b, "access_level": "metadata", "chunk_id": "other"},
        ]
        sources = method_sources(QUESTION, records)
        rows = [s for s in sources.values() if s["hit"]["document_id"] == "p1"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(
            row["quote"],
            "We used a calibrated gauge, e.g. the outlet gauge, during sampling.",
        )
        self.assertEqual(text[row["start"] - 12 : row["end"] - 12], row["quote"])
        self.assertFalse(
            method_sources("比较方法并判断谁的性能最好、是否显著", records)
        )
        self.assertFalse(any(s["hit"]["chunk_id"] == "other" for s in sources.values()))

    def test_offline_extracts_never_complete_an_inferential_comparison(self):
        a, b = corpus()
        result = synthesize(QUESTION, [a, b])
        self.assertEqual(result["mode"], "offline_extracts")
        self.assertEqual(result["model_calls"], [])
        self.assertEqual(review_outcome(result, [a, b], True), "partial")
        self.assertEqual(
            [e["quote"] for e in result["comparisons"][0]["evidence"]],
            [a["text"], b["text"]],
        )
        mirrors = [
            {**a, "doi": "10.1234/gauges"},
            {**b, "doi": "https://doi.org/10.1234/gauges"},
        ]
        self.assertIsNone(excerpt_comparison(method_sources(QUESTION, mirrors)))
        negated = {
            **b,
            "text": "We did not use a rainfall-runoff model to estimate river discharge.",
        }
        self.assertIsNone(excerpt_comparison(method_sources(QUESTION, [a, negated])))

    def model(self, change=None):
        def call(role, prompt, data, cap):
            if role == "select_method_evidence":
                value = {"refs": [x["ref"] for x in data["sentences"]][:2]}
            elif role in {"describe_study_methods", "repair_method_descriptions"}:
                value = {
                    "axis": "流量的获取方式",
                    "contrast": "一项用仪器采集流量，另一项用降雨径流模型估算。",
                    "rows": [
                        dict(ref=r["ref"], method=note)
                        for r, note in zip(
                            data["sentences"],
                            ("采用流量计观测。", "使用降雨径流模型估算流量。"),
                        )
                    ],
                }
            else:
                value = dict(
                    checks=[
                        dict(
                            note_id=r["note_id"],
                            supported=True,
                            reason="操作与该句相符",
                            source_refs=[
                                s["ref"]
                                for s in data["sentences"]
                                if ("rainfall" in s["sentence"])
                                == ("模型" in r["description"])
                            ],
                        )
                        for r in data["notes"]
                    ],
                    axis_supported=True,
                    contrast_supported=True,
                    needed=["data", "sampling"],
                )
            if change:
                change(role, value)
            return value

        return call

    def test_audit_requires_two_correct_sources_and_a_confirmed_contrast(self):
        sources = method_sources(QUESTION, corpus())
        valid = review_methods(QUESTION, sources, self.model())
        self.assertEqual(valid["status"], "supported")
        for role_change, update, expected in [
            (
                "select_method_evidence",
                lambda v: v["refs"].__setitem__(1, "other"),
                "insufficient",
            ),
            (
                "describe_study_methods",
                lambda v: v["rows"][1].update(method="流量为 85 mL"),
                "insufficient",
            ),
            (
                "verify_method_evidence",
                lambda v: v["checks"][0].update(supported=False, reason="给错论文"),
                "insufficient",
            ),
            (
                "describe_study_methods",
                lambda v: v.update(contrast="两项均研究流量，但具体流程不同。"),
                "partial",
            ),
            ("verify_method_evidence", lambda v: v.pop("checks"), "insufficient"),
            (
                "verify_method_evidence",
                lambda v: v["checks"][0].update(
                    source_refs=v["checks"][1]["source_refs"]
                ),
                "insufficient",
            ),
            (
                "verify_method_evidence",
                lambda v: v["checks"][0].update(supported="false"),
                "insufficient",
            ),
            (
                "verify_method_evidence",
                lambda v: v.update(contrast_supported=False),
                "partial",
            ),
            (
                "verify_method_evidence",
                lambda v: v.update(axis_supported=False),
                "partial",
            ),
        ]:
            with self.subTest(role=role_change, case=expected):

                def change(role, v):
                    if (
                        role.replace(
                            "repair_method_descriptions", "describe_study_methods"
                        )
                        == role_change
                    ):
                        update(v)

                actual = review_methods(QUESTION, sources, self.model(change))
                self.assertEqual(actual["status"], expected)
                self.assertNotIn("contrast", actual.get("comparison", {}))

    def test_corrective_pass_uses_frozen_sources_and_checks_the_revision(self):
        seen = []
        original = self.model()

        def call(role, task, data, maximum):
            seen.append(role)
            proposal = original(role, task, data, maximum)
            if role == "describe_study_methods":
                proposal["rows"][1]["method"] = "流量为 999 mL。"
            if role == "repair_method_descriptions":
                self.assertIn("999", str(data["repair"]["objections"]))
            return proposal

        review = review_methods(QUESTION, method_sources(QUESTION, corpus()), call)
        self.assertEqual(review["status"], "supported")
        self.assertEqual(
            seen,
            [
                "select_method_evidence",
                "describe_study_methods",
                "repair_method_descriptions",
                "verify_method_evidence",
            ],
        )
        self.assertEqual(
            [r["status"] for r in review["attempts"]], ["insufficient", "supported"]
        )
        self.assertNotIn("999", review["comparison"]["statement"])

    def test_unconfirmed_numeric_paraphrase_is_only_delivered_as_the_original_sentence(
        self,
    ):
        papers = corpus()
        papers[0]["text"] = (
            "We measured river discharge using 256 gauges while recording individual samples."
        )
        original = self.model()

        def call(role, task, data, maximum):
            if role == "describe_study_methods":
                self.assertNotIn("256", str(data["sentences"]))
            if role == "verify_method_evidence":
                self.assertTrue(any("256" in s["sentence"] for s in data["sentences"]))
                self.assertEqual(data["notes"][0]["description"], papers[0]["text"])
                self.assertNotIn("ref", data["notes"][0])
            result = original(role, task, data, maximum)
            if role == "describe_study_methods":
                result["rows"][0]["method"] = "使用 256 个流量计观测。"
            return result

        result = review_methods(QUESTION, method_sources(QUESTION, papers), call)[
            "comparison"
        ]
        self.assertEqual(result["methods"][0]["note"], "")
        self.assertEqual(result["evidence"][0]["quote"], papers[0]["text"])
        self.assertNotIn("〈参数〉", result["statement"])

    def test_harness_registers_and_reopens_each_method_sentence(self):
        import hashlib
        from reproproof.research_runtime.store import Registry
        from reproproof.research_runtime import evidence
        from reproproof.analyst.literature_view import chat_answer
        from reproproof.analyst.service import _render
        from types import SimpleNamespace

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = Registry(root / "registry", "methods")
            reg.init()
            state = {
                "papers": {},
                "request": {"question": QUESTION},
                "findings": {"answer": "answer", "claims": [], "gaps": []},
                "comparison": [],
                "hypotheses": {},
                "errors": [],
                "status": "completed",
            }
            for item in corpus():
                text = "Methods. " + item["text"]
                path = root / (item["document_id"] + ".txt")
                path.write_bytes(text.encode())
                ref = reg.register(path, "method-source-" + item["document_id"])[
                    "record"
                ]["ref"]
                start = text.index("river")
                end = start + len("river")
                with reg.db(True) as db:
                    ev = evidence.register(
                        reg,
                        db,
                        ref,
                        dict(type="text_span", char_start=start, char_end=end),
                    )["evidence"]
                state["papers"][item["document_id"]] = dict(
                    item,
                    id=item["document_id"],
                    sha256=hashlib.sha256(text.encode()).hexdigest(),
                    facts={
                        "method": dict(
                            quote="river",
                            start=start,
                            end=end,
                            artifact_ref=ref,
                            evidence_id=ev["evidence_id"],
                        )
                    },
                )
            review = review_registered_methods(
                state, reg, QUESTION, SimpleNamespace(call=self.model())
            )
            self.assertEqual(review["status"], "supported")
            comparison = review["comparison"]
            with reg.db() as db:
                for side, quote in zip(comparison["methods"], comparison["evidence"]):
                    ev = evidence.show(db, side["evidence_id"])
                    self.assertEqual(ev["selected_value"], quote["quote"])
                    self.assertEqual(ev["selector"]["char_start"], side["char_start"])
            self.assertIn(comparison["contrast"], chat_answer(state))
            self.assertIn("方法", _render(state))
            self.assertIs(review_registered_methods(state, reg, QUESTION, None), review)
