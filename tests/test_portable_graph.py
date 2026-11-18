import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from reproproof.graph_runtime import graph_backend, PORTABLE


class PortableGraphTests(unittest.TestCase):
    def test_interrupted_step_resumes_after_last_committed_node_and_keeps_backend(self):
        events = []
        with TemporaryDirectory() as temp:
            path = Path(temp) / "run.sqlite"
            with patch.dict(os.environ, {"REPROPROOF_GRAPH_BACKEND":"sqlite"}):
                graph_type, start, end, saver, engine = graph_backend(path)
            self.assertEqual(engine, PORTABLE)
            graph = graph_type(dict)
            def begin(state):
                events.append("first")
                return {"value":state["value"] + 1}
            def finish(state):
                events.append("second")
                if len(events) == 2:
                    raise InterruptedError("simulated interruption before result")
                return {"result":state["value"]}
            graph.add_node("first", begin)
            graph.add_node("second", finish)
            graph.add_edge(start,"first")
            graph.add_conditional_edges("first", lambda s: "second" if s["value"] == 8 else end)
            graph.add_edge("second",end)
            cfg = {"configurable":{"thread_id":"1"}}
            with saver.from_conn_string(path) as db:
                with self.assertRaises(InterruptedError):
                    graph.compile(checkpointer=db).invoke({"value":7},cfg)
            with patch.dict(os.environ, {"REPROPROOF_GRAPH_BACKEND":"langgraph"}):
                self.assertEqual(graph_backend(path)[-1], PORTABLE)
            with saver.from_conn_string(path) as db:
                app = graph.compile(checkpointer=db)
                self.assertEqual(app.get_state(cfg).next, ("second",))
                self.assertEqual(app.invoke(None,cfg)["result"], 8)
                self.assertEqual(app.invoke(None,cfg)["result"], 8)
                self.assertEqual(events,["first","second","second"])

    def test_unrecognized_database_is_not_reinterpreted(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)/"history.sqlite"
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE history (item TEXT)")
            db.close()
            with self.assertRaisesRegex(ValueError, "Unrecognized"):
                graph_backend(path)

