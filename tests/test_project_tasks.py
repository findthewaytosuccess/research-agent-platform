import base64
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib import request, error
from unittest.mock import patch

from reproproof.agent import run_agent
from reproproof.paper_input import extract_references
from reproproof.web import WorkbenchServer, chat_answer
from reproproof.chat_uploads import ChatUploads

ROOT=Path(__file__).resolve().parents[1]


class ResearchProjectTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out=Path(temp.name)
        self.common={"provider":"offline","embedding":"lexical","network":False}

    def test_composite_then_csv_then_report_retains_scope_and_evidence(self):
        note=self.out/"notes.md"
        note.write_text("同一测试集上的误差比较采用每个算例的均值，分别统计胜平负。",encoding="utf8")
        result=run_agent("比较方法笔记然后验算 score 列全部行均值，目标值 2.2，绝对容差 0.001，写报告。",
                         self.out,project_id="example",sources=[note],**self.common)
        first=result["project_tasks"]
        self.assertEqual([t["task"] for t in first],["review","experiment","report"])
        self.assertTrue(first[0]["evidence_ids"])
        self.assertEqual(result["status"],"needs_evidence")
        table=self.out/"scores.csv"
        table.write_text("score\n2.6\n2.8\n",encoding="utf8")
        result=run_agent("我补了 CSV，继续验算。",self.out,project_id="example",sources=[table],**self.common)
        self.assertEqual(result["project_tasks"][0]["evidence_ids"],first[0]["evidence_ids"])
        self.assertEqual(result["status"],"completed")
        self.assertEqual(result["subclaims"][0]["status"],"mismatch")
        run_id=result["subclaims"][0]["run_id"]
        with patch("reproproof.workflow.Workflow.run",side_effect=AssertionError("unexpected new experiment")):
            result=run_agent("把这个失败结果写进报告。",self.out,project_id="example",**self.common)
        self.assertEqual(result["subclaims"][0]["run_id"],run_id)
        self.assertIn("mismatch",Path(result["report"]).read_text(encoding="utf8"))

    def test_cross_turn_inputs_remain_reusable_when_csv_arrives_early(self):
        data=self.out/"table.csv"; data.write_text("cost\n5\n7\n",encoding="utf8")
        first=run_agent("验算 cost 列全部行均值",self.out,project_id="table",sources=[data],**self.common)
        self.assertEqual(first["status"],"needs_evidence")
        data.unlink()
        second=run_agent("继续，目标值 6，绝对容差 0。",self.out,project_id="table",**self.common)
        self.assertEqual(second["subclaims"][0]["metrics"]["checked_value"],"6")

    def test_paired_report_contains_rates_reversal_and_two_sources(self):
        case=json.loads((ROOT/"examples/paired/scheduling.json").read_text(encoding="utf8"))
        spec={k:case[k] for k in ("parameters","claim")}
        notes=list((ROOT/"examples/project_demo").glob("*.md"))
        first=run_agent("比较两份方法笔记，随后核验 DF 对 Base 的工期配对胜率，使用所选注册设计，并生成研究报告。",
                        self.out,project_id="paired",sources=notes,paired_spec=spec,**self.common)
        self.assertEqual(len(first["project_tasks"][0]["document_ids"]),2)
        second=run_agent("我补了 CSV，请继续上轮配对比较，列出两种口径并写入报告。",self.out,project_id="paired",
                         sources=[ROOT/"examples/paired/scheduling.csv"],**self.common)
        body=Path(second["report"]).read_text(encoding="utf8")
        chat=chat_answer(second,Path(second["study_dir"]),body)
        for text in (body,chat):
            for fact in ("2/3","1/3","I1","未达到阈值"):
                self.assertIn(fact,text)

    def test_pinned_only_and_empty_expansion(self):
        path=ROOT/"examples/ode/source.md"
        for scope in ("auto","selected","expand"):
            with self.subTest(scope=scope), patch("reproproof.papers.discover_papers",return_value={"papers":[],"errors":[]}) as discover:
                r=run_agent("请调研资料中的欧拉误差",self.out,provider="offline",embedding="lexical",network=True,
                            sources=[path],source_scope=scope)
                docs=json.loads((Path(r["study_dir"])/"documents.json").read_text(encoding="utf8"))
                self.assertEqual(len(docs),1)
                self.assertEqual(bool(discover.call_count),scope=="expand")
                self.assertGreater(r["retrieved_chunks"],0)

    def test_budget_exhaustion_is_visible_to_chat(self):
        result=run_agent("计算欧拉法终点误差",self.out,sources=[ROOT/"examples/ode/source.md"],
                         cases=[ROOT/"examples/ode/pass.json"],max_actions=1,**self.common)
        self.assertEqual(result["status"],"partial")
        self.assertIn("预算耗尽",chat_answer(result,Path(result["study_dir"]),""))

    def test_doi_in_prose_and_library_reference(self):
        self.assertEqual(extract_references("请精读 https://doi.org/10.1234/test.5678，然后比较。"),["doi:10.1234/test.5678"])
        from reproproof.library import LiteratureLibrary
        lib=LiteratureLibrary(self.out/"library.sqlite")
        row=lib.ingest([{"id":"source-a","title":"Thermal comparison","provider":"fixture","authors":["A"],
                         "access_level":"fulltext","text":"The thermal comparison used independent measurements and stable parameters.",
                         "public":False}])
        rid=row["paper_ids"][0]
        r=run_agent("请综述 thermal comparison 文献",self.out,paper_refs=["library:"+rid],**self.common)
        self.assertEqual(r["paper_count"],1)
        self.assertTrue(r["private_input"])

    def test_excerpts_do_not_complete_explicit_cross_paper_comparison(self):
        first=self.out/"first.md"; first.write_text("甲组比较了实验方法，讨论工期误差和误差单位。",encoding="utf8")
        second=self.out/"second.md"; second.write_text("乙组也关心实验方法中的工期误差，原始报告包含机器记录。",encoding="utf8")
        r=run_agent("比较两份方法笔记，总结各自的工期误差方法。",self.out,sources=[first,second],**self.common)
        s=json.loads((Path(r["study_dir"])/"synthesis.json").read_text(encoding="utf8"))
        self.assertTrue(s["claims"]);self.assertEqual(s["comparisons"],[])
        self.assertEqual(r["project_tasks"][0]["status"],"needs_evidence")
        self.assertEqual(r["status"],"needs_evidence")
        self.assertIn("两份不同来源",chat_answer(r,Path(r["study_dir"]),""))
        simple=run_agent("阅读这份资料，摘录实验方法。",self.out,sources=[first],**self.common)
        self.assertEqual(simple["status"],"completed")

    def test_report_limited_to_ordinal_regenerates_retrieval_and_citations(self):
        notes=list(sorted((ROOT/"examples/project_demo").glob("*.md")))
        first=run_agent("比较两份方法笔记里的工期与胜率。",self.out,project_id="ordinal",sources=notes,**self.common)
        ids=first["project_tasks"][0]["document_ids"]
        self.assertEqual(len(ids),2)
        second=run_agent("请只把上一轮第二篇的结论写进报告。",self.out,project_id="ordinal",**self.common)
        self.assertEqual(second["project_tasks"][0]["document_ids"],[ids[1]])
        hits=json.loads((Path(second["study_dir"])/"retrieval.json").read_text(encoding="utf8"))
        self.assertTrue(hits)
        self.assertEqual({h["document_id"] for h in hits},{ids[1]})
        report=Path(second["report"]).read_text(encoding="utf8")
        self.assertNotIn(notes[0].name,report)
        self.assertIn(notes[1].name,report)

    def test_failed_private_library_submission_marks_history_before_execution(self):
        server=WorkbenchServer(ROOT,self.out,0, auth_required=False)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        rid=server.library.ingest([{"id":"local-one","title":"Private sample","provider":"fixture","authors":["A"],
                                   "access_level":"fulltext","text":"Private study conditions.","public":False}])["paper_ids"][0]
        chat=server.chat_store.create("private")["id"]
        url=f"http://127.0.0.1:{server.server_port}"
        data={"mode":"agent","chat_id":chat,"provider":"auto","network":True,"embedding":"fastembed","sources":[],"cases":[],
              "max_actions":16,"max_experiments":1,"question":"请复现 library:"+rid}
        seen=[]
        def failed(question,out,**kwargs):
            seen.append((server.chat_is_private(chat),kwargs))
            raise ValueError("fixture")
        from time import monotonic,sleep
        with patch("reproproof.agent.run_agent",side_effect=failed):
            req=request.Request(url+"/api/jobs",data=json.dumps(data).encode(),headers={"Origin":url,"Content-Type":"application/json"})
            with request.urlopen(req,timeout=5) as res:job=json.load(res)
            deadline=monotonic()+3
            while server.job_snapshot(job["id"])["status"]!="failed" and monotonic()<deadline:sleep(.01)
        self.assertTrue(seen[0][0])
        self.assertEqual(seen[0][1]["provider"],"offline")
        self.assertFalse(seen[0][1]["network"])
        self.assertEqual(seen[0][1]["mcp_servers"],[])

    def test_private_file_upload_and_access_normal_http(self):
        server=WorkbenchServer(ROOT,self.out,0, auth_required=False)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        url=f"http://127.0.0.1:{server.server_port}"
        def post(route,data):
            obj=request.Request(url+route,data=json.dumps(data).encode(),headers={"Origin":url,"Content-Type":"application/json"})
            with request.urlopen(obj,timeout=5) as res:return json.load(res)
        chat=post("/api/chats",{})["id"]; other=post("/api/chats",{})["id"]
        upload=post("/api/uploads",{"chat_id":chat,"name":"scores.csv","content":base64.b64encode(b"score\n1\n3\n").decode()})
        values={"mode":"agent","chat_id":other,"max_actions":16,"max_experiments":1,"sources":[],"cases":[],
                "upload_ids":[upload["id"]],"provider":"auto","network":True,"embedding":"fastembed",
                "question":"请验算 score 列全部行均值，目标值 2，绝对容差 0。"}
        with self.assertRaises(error.HTTPError) as rejected:post("/api/jobs",values)
        self.assertEqual(rejected.exception.code,400)
        values["chat_id"]=chat
        import time
        with patch.dict("os.environ",{"DEEPSEEK_API_KEY":"unused"}), patch("reproproof.planner.live_client",side_effect=AssertionError("unexpected remote request")):
            job=post("/api/jobs",values)
            deadline=time.monotonic()+8
            while time.monotonic()<deadline:
                state=server.job_snapshot(job["id"])
                if state["status"] in ("failed","completed"):break
                time.sleep(.015)
        self.assertEqual(state["status"],"completed",state.get("message"))
        self.assertEqual(state["result"]["provider"],"offline")
        self.assertEqual(state["result"]["subclaims"][0]["status"],"supported")
