"""Pinned Pi RPC process. Only scoped source and development-test tools are exposed."""

import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
import uuid

from ..analyst.model import save

HERE = Path(__file__).resolve().parent
INSTALL = HERE.parents[1] / ".tools/pi-1.5.2"


def installation():
    base = Path(os.environ.get("REPROPROOF_PI_HOME") or INSTALL).resolve()
    package = base / "node_modules/@earendil-works/pi-coding-agent"
    if (
        not (package / "package.json").is_file()
        or json.loads((package / "package.json").read_bytes())["version"] != "1.5.2"
    ):
        raise ValueError(
            "Official Pi 1.5.2 is not installed in the configured tools directory"
        )
    if not shutil.which("node"):
        raise ValueError("Node 22.19+ required")
    return base, package / "dist/bundle/cli.js"


def compute(modules, data, usage_path=None):
    base, _ = installation()
    cmd = [shutil.which("node"), str(HERE / "compute.mjs"), str(base)]
    from .ownership import launch, stop, usage

    started = time.monotonic()
    proc, job = launch(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"PATH", "WINDIR", "SYSTEMROOT", "TMP", "TEMP"}
        },
    )
    try:
        stdout, stderr = proc.communicate(
            json.dumps(dict(modules=modules, data=data)).encode(), timeout=12
        )
        if usage_path:
            save(
                usage_path,
                dict(
                    wall_seconds=time.monotonic() - started,
                    cpu_seconds=usage(job),
                    gpu_seconds=0,
                    exit_code=proc.returncode,
                ),
            )
    finally:
        stop(proc, job)
    if proc.returncode:
        raise ValueError(
            "Numerical execution failed: " + stderr.decode(errors="replace")[-1300:]
        )
    return json.loads(stdout)


def run_pi(work, prompt, meter, session_id, cancel=None):
    if os.getenv("REPROPROOF_PI_BUDGET_MODE", "soft").lower() != "soft":
        raise ValueError("Pi cannot enforce a hard per-task provider limit; use a bounded model adapter")
    base, cli = installation()
    work = Path(work).resolve()
    home = work / "pi-agent"
    home.mkdir(exist_ok=True)
    projects = work / "source"
    projects.mkdir(exist_ok=True)
    profile = meter.profile
    if profile == "deepseek":
        model = os.environ.get("DEEPSEEK_MODEL") or "deepseek-flash"
        api = "https://api.deepseek.com/v1"
        secret = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("DEEPSEEK_APIKEY")
        if not secret:
            raise ValueError("DeepSeek profile unavailable")
    else:
        from urllib.parse import urlsplit

        api = os.environ.get("LOCAL_BASE_URL", "")
        model = os.environ.get("LOCAL_MODEL_NAME", "")
        if urlsplit(api).hostname not in {"127.0.0.1", "localhost", "::1"} or not model:
            raise ValueError("Local model unavailable")
        secret = os.environ.get("LOCAL_API_KEY") or "local"
    save(
        home / "models.json",
        {
            "providers": {
                "research": {
                    "baseUrl": api,
                    "api": "openai-completions",
                    "apiKey": "$RESEARCH_MODEL_SECRET",
                    "models": [
                        {
                            "id": model,
                            "reasoning": False,
                            "maxTokens": 6000,
                            "contextWindow": 100000,
                        }
                    ],
                }
            }
        },
    )
    save(
        home / "settings.json",
        {"retry": {"enabled": False}, "compaction": {"enabled": False}},
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "PATH",
            "SYSTEMROOT",
            "TEMP",
            "TMP",
            "WINDIR",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
            "COMSPEC",
            "LOCALAPPDATA",
            "APPDATA",
        }
    }
    env.update(
        PI_CODING_AGENT_DIR=str(home),
        RESEARCH_MODEL_SECRET=secret,
        REPRO_SCI_WORK=str(projects),
        REPRO_SCI_RUNNER=str(HERE / "compute.mjs"),
        REPRO_PI_INSTALL=str(base),
        NODE_USE_ENV_PROXY="1",
    )
    args = [
        shutil.which("node"),
        str(cli),
        "--mode",
        "rpc",
        "--provider",
        "research",
        "--model",
        model,
        "--thinking",
        "off",
        "--no-builtin-tools",
        "--no-extensions",
        "--no-skills",
        "--no-mcp",
        "--no-context-files",
        "--no-prompt-templates",
        "--extension",
        str(HERE / "pi-tools.ts"),
        "--session-dir",
        str(home / "sessions"),
        "--session-id",
        session_id,
        "--system-prompt",
        "Implement numerical scientific projects. Use only inspect_project, write_module and test_project. Inspect first, edit actual files, run the test and fix errors. No shell or network in the numerical VM. Report missing evidence rather than inventing it.",
    ]
    inbox = queue.Queue()
    events = []
    rid = uuid.uuid4().hex
    started = time.monotonic()
    if (
        meter.remaining() < 5
        or len(meter.calls) >= meter.limit["model_calls"]
        or meter.tokens >= meter.limit["total_tokens"]
    ):
        raise ValueError("Shared research budget exhausted")
    with (work / "pi.stderr.log").open("ab") as err:
        from .ownership import launch, stop

        p, owned = launch(
            args,
            cwd=work,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        def drain():
            try:
                for line in p.stdout:
                    try:
                        inbox.put(json.loads(line))
                    except ValueError:
                        continue
            finally:
                inbox.put(None)

        def errors():
            remaining = 128000
            with p.stderr:
                for line in p.stderr:
                    data = line.replace(secret.encode(), b"[redacted]")[:remaining]
                    if data:
                        err.write(data)
                        remaining -= len(data)

        stderr_reader = threading.Thread(target=errors, daemon=True)
        stderr_reader.start()
        threading.Thread(target=drain, daemon=True).start()

        def command(value):
            p.stdin.write((json.dumps(value, ensure_ascii=False) + "\n").encode())
            p.stdin.flush()

        from .rpc_state import Lifecycle

        lifecycle = Lifecycle(rid)
        accepted = False
        settled = False
        error = None
        calls = 0
        message = ""
        quota = getattr(meter, "quota", None)
        allotted_calls = meter.limit["model_calls"] - len(meter.calls)
        allotted_tokens = meter.limit["total_tokens"] - meter.tokens
        allocated = sent = False
        last_receipt_at = started
        remaining_tokens = allotted_tokens

        def charge(msg, measured):
            nonlocal remaining_tokens, last_receipt_at
            now = time.monotonic()
            actual = measured if type(measured) is int and measured >= 0 else None
            cost = remaining_tokens if actual is None else actual
            if quota:
                quota.external_receipt(rid, f"{rid}/{calls}", actual)
            meter.calls.append(dict(role="pi.coding", model=msg.get("model", model),
                                    status=msg.get("stopReason", "unconfirmed"),
                                    usage={"total_tokens": actual} if actual is not None else {},
                                    accounting_basis="provider" if actual is not None else "unknown",
                                    accounted_tokens=cost, budget_mode="soft", seconds=round(now-last_receipt_at,3),
                                    timing_basis="elapsed_between_rpc_receipts"))
            last_receipt_at = now
            meter.tokens += cost
            remaining_tokens = max(0, remaining_tokens - cost)
            save(work / "budget-checkpoint.json", meter.summary())

        try:
            if quota:
                allotted_calls, remaining_tokens = quota.external_allocation(rid, allotted_calls, allotted_tokens)
                allocated = True
            sent = True
            command(dict(id=rid, type="prompt", message=prompt))
            while True:
                if cancel and cancel.exists():
                    raise ValueError("Project cancelled")
                if meter.remaining() <= 1 or time.monotonic() - started > 240:
                    raise ValueError("Pi deadline reached")
                try:
                    v = inbox.get(timeout=0.25)
                except queue.Empty:
                    continue
                if v is None:
                    raise ValueError("Pi exited before settlement")
                kind = v.get("type")
                lifecycle.consume(v)
                accepted, settled = lifecycle.accepted, lifecycle.settled
                if lifecycle.handled:
                    return {"status": "handled", "events": events}
                if kind == "tool_execution_end":
                    events.append(
                        dict(
                            tool=v.get("toolName"),
                            failed=v.get("isError", False),
                            result=str(v.get("result", {}).get("content", []))[:1500],
                        )
                    )
                if (
                    kind == "message_end"
                    and v.get("message", {}).get("role") == "assistant"
                ):
                    msg = v["message"]
                    u = msg.get("usage") or {}
                    calls += 1
                    message = " ".join(
                        v.get("text", "")
                        for v in msg.get("content", [])
                        if v.get("type") == "text"
                    )[:1400]
                    measured = u.get("totalTokens")
                    charge(msg, measured)
                    if msg.get("stopReason") in ("error", "aborted"):
                        error = str(msg.get("errorMessage", "provider error")).replace(
                            secret, "[redacted]"
                        )[:340]
                    if (
                        calls > allotted_calls or meter.tokens > meter.limit["total_tokens"]
                        or ((calls >= allotted_calls or remaining_tokens <= 0) and msg.get("stopReason") == "toolUse")
                    ):
                        raise ValueError(
                            "Pi shared budget reached (post-response token limit)"
                        )
                if accepted and settled:
                    break
            if error:
                raise ValueError(error)
            return dict(status="settled", events=events, calls=calls, message=message)
        except (ValueError, OSError) as exc:
            error = str(exc).replace(secret, "[redacted]")[:340]
            raise ValueError(error) from None
        finally:
            save(
                work / "pi-receipt.json",
                dict(
                    session=session_id,
                    request=rid,
                    accepted=accepted,
                    settled=settled,
                    events=events,
                    calls=calls,
                    seconds=time.monotonic() - started,
                    error=error,
                ),
            )
            try:
                command(dict(id=uuid.uuid4().hex, type="abort"))
                p.stdin.close()
                p.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if owned:
                import win32job

                info = win32job.QueryInformationJobObject(
                    owned, win32job.JobObjectBasicAccountingInformation
                )
                counters = {
                    k: int(info[k])
                    for k in ("TotalKernelTime", "TotalUserTime")
                    if isinstance(info.get(k), int)
                }
            else:
                counters = {}
            log = json.loads((work / "pi-receipt.json").read_bytes())
            log["cpu_seconds"] = (
                sum(counters.values()) / 10**7 if len(counters) == 2 else None
            )
            save(work / ("rpc-" + rid + ".json"), log)
            stop(p, owned)
            p.stdout.close()
            stderr_reader.join(timeout=2)
            if sent and not lifecycle.handled and (not settled or calls == 0):
                calls += 1
                charge({}, None)
            if allocated:
                quota.release_external(rid)
