import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from reproproof.agent import run_agent
from reproproof.intent import classify_intent


class OrganizeAgentTests(unittest.TestCase):
    def test_new_task_intents_and_empty_query_preparation(self):
        self.assertEqual(classify_intent("整理图神经网络文献")["intent"],"literature_organize")
        self.assertEqual(classify_intent("请复现这篇论文，先制定方案")["intent"],"paper_reproduction")
        intent={"intent":"literature_organize","query":"","reason":"需要整理","confidence":.9}
        prepared={**intent,"query":"graph neural networks","query_preparation_required":False}
        with TemporaryDirectory() as tmp, patch("reproproof.intent.route_intent",return_value=intent), \
             patch("reproproof.intent.prepare_search_query",return_value=prepared) as prepare, \
             patch("reproproof.papers.discover_papers",return_value={"papers":[],"errors":[],"requests":1}):
            result=run_agent("整理文献",Path(tmp),provider="offline",embedding="lexical")
            prepare.assert_called_once()
            self.assertEqual(result["status"],"needs_evidence")
            self.assertIn("未取得",result["stop_reason"])
