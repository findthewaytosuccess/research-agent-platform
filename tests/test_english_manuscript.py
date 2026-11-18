import re
import unittest
from reproproof.manuscript import _evidence_sentence,_validate_draft
from reproproof.planner import live_client,PlanError

class EnglishManuscriptTests(unittest.TestCase):
    def test_english_counterexample_verdict_keeps_scope_and_failure(self):
        e={'id':'E1','protocol':{'recipe_id':'adam_counterexample','parameters':{'C':3.0,'alpha':0.5,'steps':3000}},
           'verification':{'status':'mismatch'}}
        text=_evidence_sentence(e,'en')
        self.assertFalse(re.search(r'[\u3400-\u9fff]',text))
        for token in ['E1','mismatch','failed','3000','MNIST/CIFAR','does not establish asymptotic convergence']:
            self.assertIn(token,text)
        e['verification']['status']='supported'
        self.assertIn('All preregistered finite-trajectory checks passed',_evidence_sentence(e,'en'))

    def test_long_request_timeout_is_bounded_before_network(self):
        for value in [0,241,True,'180']:
            with self.assertRaises(PlanError):live_client('deepseek',timeout_seconds=value)

    def test_section_validation_never_accepts_unverified_observation(self):
        value={'abstract':'unused section-only field','sections':[{'heading':'Methods','paragraphs':[
            {'text':'We observed an improvement.','kind':'observation','source_ids':[],'evidence_ids':['E9']}]}]}
        with self.assertRaises(ValueError):_validate_draft(value,[],[],min_sections=1,require_abstract=False)

    def test_final_manuscript_still_requires_typed_abstract(self):
        paragraph={'text':'We propose a sensitivity analysis.','kind':'proposal','source_ids':[],'evidence_ids':[]}
        value={'abstract':'An untyped abstract.','sections':[{'heading':'Methods','paragraphs':[paragraph]}]*3}
        with self.assertRaisesRegex(ValueError,'abstract'):_validate_draft(value,[],[])
        _validate_draft(value,[],[],min_sections=1,require_abstract=False)

if __name__=='__main__':unittest.main()
