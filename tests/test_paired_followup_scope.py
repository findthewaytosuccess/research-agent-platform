"""Regression for the browser's explicit request to show both paired rules."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from reproproof.agent import run_agent
from reproproof.engine import replay
from reproproof.protocol_scope import protocol_alignment

ROOT=Path(__file__).resolve().parents[1]


class PairedFollowupScopeTests(unittest.TestCase):
    def test_csv_followup_can_report_both_rules_without_changing_frozen_claim(self):
        design=json.loads((ROOT/'examples/paired/scheduling.json').read_text(encoding='utf-8'))
        spec={k:design[k] for k in ('parameters','claim')}
        with TemporaryDirectory() as temp:
            options={'out':Path(temp),'project_id':'paired-followup','provider':'offline','network':False,'embedding':'lexical'}
            first=run_agent('比较两份方法笔记，随后核验 DF 对 Base 的工期配对胜率，使用所选注册设计，并生成研究报告。',
                sources=[ROOT/'examples/project_demo/mean_protocol.md',ROOT/'examples/project_demo/best_protocol.md'],paired_spec=spec,**options)
            self.assertEqual(first['status'],'needs_evidence')
            second=run_agent('我补了 CSV，请继续上轮配对比较，沿用刚才的注册设计。列出均值口径和最好值口径的工期胜率、平局分母及 I1 为什么改变胜负，写入研究报告并给出独立核验证据。',
                sources=[ROOT/'examples/paired/scheduling.csv'],**options)
            self.assertEqual(second['status'],'completed')
            result=replay(Path(second['subclaims'][0]['run_dir']))
            self.assertTrue(result['verification_recomputed'])
            self.assertEqual(result['metrics']['mean']['win_rate'],'2/3')
            self.assertEqual(result['metrics']['best']['win_rate'],'1/3')
            from reproproof.web import chat_answer
            body=Path(second['report']).read_text(encoding='utf-8')
            for text in (body,chat_answer(second,Path(second['study_dir']),body)):
                self.assertIn('I1：DF 为 10，基线均值参考为 12、最好值参考为 8',text)
                self.assertIn('均值口径为胜，最好值口径为负',text)
            protocol=json.loads((Path(second['subclaims'][0]['run_dir'])/'protocol.json').read_text(encoding='utf-8'))
            self.assertEqual(protocol['claim']['rule'],'mean')

    def test_single_conflicting_rule_is_still_rejected(self):
        design=json.loads((ROOT/'examples/paired/scheduling.json').read_text(encoding='utf-8'))
        okay,reason=protocol_alignment('仅按最好值口径核验DF对Base的工期配对胜率。',design)
        self.assertFalse(okay);self.assertIn('口径',reason)
        for question in ('同时列出均值口径和最好值口径的工期胜率。','列出平均口径与最佳口径的工期胜率。'):
            self.assertTrue(protocol_alignment(question,design)[0])
