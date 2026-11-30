"""Exercise a real authenticated FastAPI study, message, frozen revision and archive on public inputs."""

from io import BytesIO
import json
import os
import secrets
import time
import uuid
import zipfile


def exercise(run, root, product):
    from fastapi.testclient import TestClient
    from reproproof.api import create_app
    from reproproof.auth.config import Settings
    from reproproof.library import LiteratureLibrary

    settings = Settings.from_env()
    if not settings.database.startswith(
        "reproproof_chat_test_"
    ) or not settings.database.endswith("_live"):
        raise ValueError("Use an isolated, explicitly configured live test database")
    folder = root / "http-acceptance"
    folder.mkdir(exist_ok=False)
    os.environ["REPROPROOF_CHAT_BACKEND"] = "mysql"
    app = create_app(
        product,
        folder,
        auth_required=True,
        auth_settings=settings,
        identity_secret=secrets.token_hex(32),
    )
    key = os.getenv("DEEPSEEK_APIKEY") or os.environ["DEEPSEEK_API_KEY"]
    audit = {"public_fixture": True, "passed": False, "cases": []}
    try:
        with TestClient(
            app,
            base_url="http://localhost:8765",
            headers={"Origin": "http://localhost:8765"},
        ) as client:
            login = client.post("/api/auth/api-key/login", json={"apiKey": key})
            login.raise_for_status()
            principal = login.json()["user"]["principalId"]
            with LiteratureLibrary(
                folder / "users" / principal / "library.sqlite"
            ) as lib:
                pid = lib.ingest(
                    [
                        dict(
                            title="Public synthetic gauge note",
                            provider="crossref",
                            public=True,
                            access_level="abstract",
                            abstract="The North gauge measured 20 millimetres in all five trials. The South gauge was not measured. The note contains no radar observations.",
                        )
                    ]
                )["paper_ids"][0]
            for name, q in (
                (
                    "fact",
                    "Only use the provided paper. Answer in English. End with one line: Final answer: <short answer>.\nHow many millimetres did the North gauge measure?",
                ),
                (
                    "neutral",
                    "Only use the provided abstract. End with one line: Final answer: LETTER.\nClaim: Radar predicted the change in pressure.\n(A) SUPPORT\n(B) CONTRADICT\n(C) NOINFO",
                ),
            ):
                run.OWNER.set("http-" + name)
                run.GROUP.set("http")
                chat = client.post(
                    "/api/chats", json={"title": "R2 public acceptance " + name}
                ).json()["id"]
                job = client.post(
                    "/api/conversation-study",
                    json={
                        "chat_id": chat,
                        "request_id": uuid.uuid4().hex,
                        "request": dict(
                            question=q,
                            model_profile="deepseek",
                            mode="harness",
                            corpus_mode="provided",
                            materials=["library:" + pid],
                            budget=dict(
                                model_calls=10,
                                total_tokens=28000,
                                wall_time_seconds=120,
                                search_requests=0,
                                papers_to_read=4,
                            ),
                        ),
                    },
                )
                job.raise_for_status()
                jid = job.json()["id"]
                until = time.monotonic() + 160
                while time.monotonic() < until:
                    status = client.get("/api/jobs/" + jid).json()["status"]
                    if status in {"completed", "failed", "cancelled"}:
                        break
                    time.sleep(0.4)
                message = client.get("/api/chats/" + chat).json()["messages"][-1]
                result = message.get("result") or {}
                sid = result.get("session_id")
                rev = result.get("revision")
                if not sid:
                    raise RuntimeError("No published revision: " + status)
                state = client.get(f"/api/deep/{sid}/state", params={"revision": rev})
                state.raise_for_status()
                st = state.json()
                exported = client.get(
                    f"/api/deep/{sid}/export", params={"revision": rev}
                )
                exported.raise_for_status()
                with zipfile.ZipFile(BytesIO(exported.content)) as archive:
                    arch = json.loads(archive.read("research_summary.json"))
                same = all(
                    result.get(k) == st.get(k) == arch.get(k)
                    for k in (
                        "workflow_status",
                        "goal_status",
                        "execution_status",
                        "decision",
                    )
                )
                d = st["decision"]
                truth = (
                    d["choice"] == "C"
                    if name == "neutral"
                    else "20" in d["answer"]["text"]
                )
                audit["cases"].append(
                    dict(
                        name=name,
                        job=status,
                        revision=rev,
                        decision=d,
                        message=message["content"],
                        persisted_and_exported=same,
                        passed=bool(same and truth and d["stance"] == "answered"),
                        report=st["report"],
                    )
                )
        audit["passed"] = len(audit["cases"]) == 2 and all(
            c["passed"] for c in audit["cases"]
        )
    finally:
        run.save(folder / "receipt.json", audit)
    if not audit["passed"]:
        raise ValueError("Inspect HTTP receipt")
