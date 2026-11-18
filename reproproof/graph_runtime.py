"""Use native LangGraph when installed, or run this project's sequential state graphs on SQLite.

The portable scheduler persists JSON state and the next node after each completed
step. It has its own database format. Existing runs always resume on their original
backend. External side effects written by an interrupted node can precede its checkpoint.
"""
from contextlib import closing, contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sqlite3

START = "__start__"
END = "__end__"
PORTABLE = "SQLite-sequential"


def graph_backend(checkpoint):
    path = Path(checkpoint)
    requested = os.environ.get("REPROPROOF_GRAPH_BACKEND", "auto").lower()
    if requested not in {"auto", "sqlite", "langgraph"}:
        raise ValueError("REPROPROOF_GRAPH_BACKEND must be auto, sqlite, or langgraph")
    if path.is_file():
        with closing(sqlite3.connect(path)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "rp_state" in tables:
            requested = "sqlite"
        elif "checkpoints" in tables:
            requested = "langgraph"
        elif tables:
            raise ValueError("Unrecognized research checkpoint format")
    if requested != "sqlite":
        try:
            from langgraph.graph import StateGraph, START as native_start, END as native_end
            from langgraph.checkpoint.sqlite import SqliteSaver
        except ImportError as exc:
            if requested == "langgraph":
                raise RuntimeError("Native LangGraph checkpoints require langgraph and langgraph-checkpoint-sqlite.") from exc
        else:
            return StateGraph, native_start, native_end, SqliteSaver, "LangGraph"
    return SequentialGraph, START, END, LocalCheckpoints, PORTABLE


@dataclass
class Snapshot:
    values: dict
    next: tuple


class LocalCheckpoints:
    @staticmethod
    @contextmanager
    def from_conn_string(filename):
        # A separate write transaction serializes competing continuations without
        # preventing the execution connection from committing individual steps.
        with closing(sqlite3.connect(str(filename) + ".lock", timeout=30)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            with closing(sqlite3.connect(filename)) as db:
                db.execute("CREATE TABLE IF NOT EXISTS rp_state (thread TEXT PRIMARY KEY, state TEXT NOT NULL, next_node TEXT NOT NULL)")
                db.commit()
                yield db


class SequentialGraph:
    def __init__(self, state_type):
        self.nodes = {}
        self.edges = {}

    def add_node(self, name, action):
        if name in self.nodes:
            raise ValueError("duplicate graph node: " + name)
        self.nodes[name] = action

    def add_edge(self, origin, target):
        if origin in self.edges:
            raise ValueError("portable graph supports one transition per node")
        self.edges[origin] = target

    def add_conditional_edges(self, origin, decide):
        self.add_edge(origin, decide)

    def compile(self, *, checkpointer):
        return SequentialRun(self, checkpointer)

    def draw_mermaid(self):
        rows = ["flowchart TD"]
        for name in self.nodes:
            rows.append(f'    {name}["{name}"]')
        for origin, target in self.edges.items():
            if isinstance(target, str):
                rows.append(f"    {origin} --> {target}")
            else:
                rows.append(f'    {origin} -.-> decision_{origin}{{"conditional route"}}')
        return "\n".join(rows)


class SequentialRun:
    def __init__(self, graph, db):
        self.graph = graph
        self.db = db

    def get_graph(self):
        return self.graph

    def get_state(self, config):
        thread = config["configurable"]["thread_id"]
        row = self.db.execute("SELECT state, next_node FROM rp_state WHERE thread=?", (thread,)).fetchone()
        if row is None:
            return Snapshot({}, ())
        return Snapshot(json.loads(row[0]), () if row[1] == END else (row[1],))

    def _next(self, origin, state):
        transition = self.graph.edges[origin]
        target = transition(state) if callable(transition) else transition
        if target != END and target not in self.graph.nodes:
            raise ValueError(f"unregistered next node {target!r}")
        return target

    def _commit(self, config, state, next_node):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO rp_state VALUES (?, ?, ?)",
                            (config["configurable"]["thread_id"], json.dumps(state, ensure_ascii=False, allow_nan=False), next_node))

    def update_state(self, config, changes, *, as_node):
        state = {**self.get_state(config).values, **changes}
        self._commit(config, state, self._next(as_node, state))

    def invoke(self, inputs, config):
        if inputs is None:
            prior = self.get_state(config)
            state = prior.values
            if not prior.next:
                return state
            node = prior.next[0]
        else:
            state = dict(inputs)
            node = self._next(START, state)
            self._commit(config, state, node)
        for _ in range(config.get("recursion_limit", 32)):
            if node == END:
                break
            updates = self.graph.nodes[node](state.copy())
            state.update(updates)
            node = self._next(node, state)
            self._commit(config, state, node)
        if node != END:
            raise RuntimeError("Research graph exceeded its step budget; checkpoint retained")
        return state
