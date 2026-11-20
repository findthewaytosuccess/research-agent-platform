"""Native ASGI entry, typed API contracts and loopback policy."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI
from fastapi.testclient import TestClient

from reproproof.web import create_app


class FastAPIWorkbenchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = create_app(out=self.root, auth_required=False)
        self.assertIsInstance(self.app, FastAPI)
        self.base = "http://127.0.0.1:8765"
        self.client = self.enter_client(self.app)

    def enter_client(self, app):
        c = TestClient(app, base_url=self.base, headers={"Origin": self.base})
        c.__enter__()
        self.addCleanup(c.__exit__, None, None, None)
        return c

    def test_openapi_and_local_documentation(self):
        schema = self.client.get("/openapi.json").json()
        self.assertEqual(schema["openapi"], "3.1.0")
        for path in (
            "/api/turns",
            "/api/jobs",
            "/api/deep/{sid}/export",
            "/api/deep/{sid}/experiment/{step}/{name}",
            "/api/library/attach-pdf",
            "/api/writing/jobs",
            "/api/figures/jobs",
            "/api/mcp/call",
        ):
            self.assertIn(path, schema["paths"])
        op = schema["paths"]["/api/turns"]["post"]
        self.assertEqual(
            op["requestBody"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/TurnRequest",
        )
        self.assertIn("application/x-ndjson", op["responses"]["200"]["content"])
        self.assertNotIn("422", op["responses"])
        docs = self.client.get("/docs")
        self.assertEqual(docs.status_code, 200)
        self.assertIn("/docs-assets/swagger-ui-bundle.js", docs.text)
        self.assertNotIn("cdn.jsdelivr.net", docs.text)
        self.assertEqual(self.client.get("/docs-assets/swagger-ui.css").status_code, 200)

    def test_boundary_and_strict_validation_before_write(self):
        res = self.client.post(
            "/api/chats", json={"title": "x"}, headers={"Origin": "https://outside.example"}
        )
        self.assertEqual(res.status_code, 403)
        self.assertEqual(
            self.client.get("/api/catalog", headers={"Host": "outside.example"}).status_code, 403
        )
        self.assertEqual(
            self.client.post(
                "/api/chats", content=b"x" * 131073, headers={"Content-Type": "application/json"}
            ).status_code,
            413,
        )
        self.assertEqual(self.client.post("/api/chats", json={"unknown": False}).status_code, 400)
        self.assertEqual(
            self.client.post(
                "/api/jobs",
                json={
                    "question": "hello",
                    "sources": [],
                    "cases": [],
                    "max_actions": True,
                    "max_experiments": 0,
                },
            ).status_code,
            400,
        )
        self.assertEqual(self.client.get("/api/chats").json()["chats"], [])
        self.assertIn(
            "sandbox", self.client.get("/artifacts/no-such.pdf").headers["Content-Security-Policy"]
        )

    def test_separate_apps_own_separate_workspaces(self):
        created = self.client.post("/api/chats", json={"title": "隔离检查"})
        self.assertEqual(created.status_code, 201)
        second = self.enter_client(create_app(out=self.root / "other", auth_required=False))
        self.assertEqual(second.get("/api/chats/" + created.json()["id"]).status_code, 404)
        self.assertEqual(self.client.get("/api/chats/" + created.json()["id"]).status_code, 200)
