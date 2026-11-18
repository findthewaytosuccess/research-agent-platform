import json
import math
from pathlib import Path
import unittest

from reproproof.adapters import jssp_schedule, ode_decay


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def prepare(adapter, relative):
    path = EXAMPLES / relative
    case = json.loads(path.read_text(encoding="utf-8"))
    inputs = {name: path.parent / value for name, value in case["inputs"].items()}
    return inputs, case["parameters"], case["claim"], adapter.produce(inputs, case["parameters"])


class AdapterTests(unittest.TestCase):
    def test_fine_euler_and_coarse_euler_use_same_oracle(self):
        for path, status in [("ode/pass.json", "supported"), ("ode/coarse.json", "mismatch")]:
            with self.subTest(path=path):
                result = ode_decay.verify(*prepare(ode_decay, path))
                self.assertEqual(result["status"], status)
                self.assertEqual(result["metrics"]["analytic_endpoint"], math.exp(-1))
                self.assertEqual(result["metrics"]["absolute_tolerance"], 0.005)

    def test_substituting_exact_endpoint_cannot_prove_euler_ran(self):
        inputs, parameters, claim, observation = prepare(ode_decay, "ode/coarse.json")
        observation["values"][-1] = math.exp(-1)
        self.assertEqual(ode_decay.verify(inputs, parameters, claim, observation)["status"], "mismatch")

    def test_rejects_nonfinite_trajectory(self):
        inputs, parameters, claim, observation = prepare(ode_decay, "ode/pass.json")
        observation["values"][-1] = math.nan
        self.assertEqual(ode_decay.verify(inputs, parameters, claim, observation)["status"], "insufficient_evidence")

    def test_two_schedules_have_same_max_end_but_different_verdict(self):
        for path, status in [("jssp/pass.json", "supported"), ("jssp/overlap.json", "mismatch")]:
            with self.subTest(path=path):
                result = jssp_schedule.verify(*prepare(jssp_schedule, path))
                self.assertEqual(result["status"], status)
                self.assertEqual(result["metrics"]["max_end"], 55)
                if status == "mismatch":
                    self.assertEqual(result["metrics"]["overlap_interval"], [21, 22])
                    self.assertNotIn("makespan", result["metrics"])

    def test_strict_v1_requires_its_own_verifier(self):
        inputs, parameters, claim, observation = prepare(jssp_schedule, "jssp/pass.json")
        parameters["semantics"] = "strict_v1_buffered_assembly"
        self.assertEqual(jssp_schedule.verify(inputs, parameters, claim, observation)["status"],
                         "insufficient_evidence")

    def test_scalar_alone_cannot_prove_schedule_feasibility(self):
        inputs, parameters, claim, observation = prepare(jssp_schedule, "jssp/pass.json")
        del observation["rows"]
        self.assertEqual(jssp_schedule.verify(inputs, parameters, claim, observation)["status"],
                         "insufficient_evidence")


if __name__ == "__main__":
    unittest.main()
