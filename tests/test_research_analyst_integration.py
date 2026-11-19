import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.analyst import materials, pilot, service
from reproproof.analyst.model import Meter
from reproproof.analyst.presentation import project
from reproproof.research_runtime.store import Registry


class IntegrationTests(unittest.TestCase):
    def test_real_runtime_with_synthetic_model_fixture(self):
        def factory(provider, **kw):
            def respond(messages):
                payload = json.loads(messages[-1]["content"])
                return (
                    {"queries": ["rainfall measurement"]}
                    if isinstance(payload, str)
                    else {"promote": [payload["candidates"][0]["id"]]}
                )

            return "fixture", respond

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg = Registry(root / "registry", "fixture")
            reg.init()
            r = pilot.run(
                Path(__file__).resolve().parents[1] / "examples/analyst",
                root / "pilot",
                reg,
                Meter("local", {}, factory),
                2,
            )
            self.assertEqual(r["figure_status"], "completed")
            self.assertEqual(r["denominator"], 2)
            with reg.db() as db:
                self.assertEqual(json.loads(reg.read(db, r["metrics_ref"]))["macro"], r["macro"])
            self.assertTrue((root / "pilot/costs.csv").exists())

    def test_explicit_citation_direction_requires_reference_entry(self):
        a = dict(
            id="a",
            title="Synthetic rainfall station methods",
            text="Methods\nCalibration.\nReferences\nSynthetic delayed sensor models",
        )
        b = dict(
            id="b",
            title="Synthetic delayed sensor models",
            text="A mention of Synthetic rainfall station methods in the introduction.",
        )
        self.assertEqual(materials.cited(a, [a, b]), [b])
        self.assertEqual(materials.cited(b, [a, b], True), [a])
        self.assertFalse(materials.cited(a, [a, b], True))

    def test_pilot_supersedes_literature_only_headline_without_model_call(self):
        s = dict(
            request={"question": "test"},
            papers={},
            comparison=[],
            hypotheses={},
            findings={"answer": "still to run", "gaps": [{"text": "No test yet"}]},
            pilot={"update": {"statement": "measured decrease"}},
            protocol={},
        )
        project(s)
        self.assertEqual(s["findings"]["answer"].count("measured decrease"), 1)
        self.assertEqual(s["findings"]["literature_only_answer"], "still to run")
        self.assertNotIn("No test yet", str(s["findings"]["gaps"]))

    def test_auto_policy_does_not_forward_user_files(self):
        with TemporaryDirectory() as tmp, patch.dict("os.environ", {"DEEPSEEK_APIKEY": "not-a-real-key"}):
            self.assertEqual(
                service.configured({"question": "x", "materials": ["private.md"]}, tmp)["model_profile"],
                "local",
            )
            self.assertEqual(service.configured({"question": "x"}, tmp)["model_profile"], "deepseek")
