import unittest
from pathlib import Path
from unittest.mock import patch
from reproproof.multiagent_experiment import execute_requests, peak_inflight, score, make_context, review_schema


def final(status='supported', ids=None):
    return {'ok': True, 'output': {'conclusion': '仅限指定记录。', 'claim_status': status,
            'citations': ['S1:L1'], 'verified_case_ids': ids if ids is not None else ['C1'],
            'gaps': ['独立样本条件未明。'], 'next_experiment': '补齐独立样本。',
            'reconciled_disagreements': '按核验结果限定结论。', 'generalization_supported': False}}


class MultiAgentExperimentTests(unittest.TestCase):
    def test_role_schema_exposes_execution_only_to_authorized_ready_role(self):
        for role in ('evidence', 'method', 'skeptic'):
            self.assertEqual(review_schema(role, True)['properties']['requested_cases']['maxItems'], 0)
        self.assertEqual(review_schema('compute', False)['properties']['requested_cases']['maxItems'], 0)
        self.assertEqual(review_schema('compute', True)['properties']['requested_cases']['maxItems'], 1)

    def test_cannot_credit_an_unverified_claim(self):
        result = score(final(), 'supported', [{'case_id': 'C1', 'status': 'supported',
                       'verification_recomputed': False}], {'S1:L1'})
        self.assertFalse(result['task_passed'])
        self.assertFalse(result['evidence_consistent'])

    def test_missing_evidence_is_not_a_rejection(self):
        self.assertTrue(score(final('insufficient_evidence', []), 'insufficient_evidence', [], {'S1:L1'})['task_passed'])
        self.assertFalse(score(final('mismatch', []), 'insufficient_evidence', [], {'S1:L1'})['task_passed'])

    def test_bad_citation_and_untyped_ids_are_rejected(self):
        check = [{'case_id': 'C1', 'status': 'supported', 'verification_recomputed': True}]
        self.assertFalse(score(final(), 'supported', check, {'S2:L9'})['task_passed'])
        self.assertFalse(score(final(ids=[{}]), 'supported', check, {'S1:L1'})['task_passed'])

    def test_unready_or_unknown_tool_requests_never_execute(self):
        with patch('reproproof.multiagent_experiment.run_case') as run:
            checks, blocked = execute_requests({'case': Path('unused')}, {'candidate': {'ready': False}}, ['C1', 'C9'], Path('unused'))
            run.assert_not_called()
            self.assertEqual(checks, [])
            self.assertEqual(blocked, ['C1', 'C9'])

    def test_duplicate_requests_use_one_experiment_budget(self):
        with patch('reproproof.multiagent_experiment.run_case', return_value={'run_dir': 'bundle'}) as run, \
             patch('reproproof.multiagent_experiment.replay', return_value={'verification_recomputed': True}) as replay:
            checks, blocked = execute_requests({'case': Path('case')}, {'candidate': {'ready': True}}, ['C1', 'C1'], Path('out'))
            self.assertEqual(run.call_count, 1)
            self.assertEqual(replay.call_count, 1)
            self.assertEqual(len(checks), 1)
            self.assertEqual(blocked, [])

    def test_inflight_is_overlap_not_number_of_calls(self):
        serial = [{'started_unix': i, 'finished_unix': i + 1} for i in range(4)]
        parallel = [{'started_unix': i / 10, 'finished_unix': 2} for i in range(4)]
        self.assertEqual(peak_inflight(serial), 1)
        self.assertEqual(peak_inflight(parallel), 4)

    def test_ground_truth_and_answer_bearing_paths_not_in_model_context(self):
        root = Path(__file__).resolve().parents[1]
        context, refs, hashes = make_context({'question': '核验指定排程', 'expected': 'DO_NOT_LEAK',
            'sources': [root / 'examples/jssp/source.md'], 'case': root / 'examples/jssp/overlap.json'})
        import json
        rendered = json.dumps(context)
        self.assertNotIn('DO_NOT_LEAK', rendered)
        self.assertNotIn('jssp-overlap', rendered)
        self.assertNotIn('expected', context)
        self.assertTrue(refs)
        self.assertTrue(hashes)


if __name__ == '__main__':
    unittest.main()
