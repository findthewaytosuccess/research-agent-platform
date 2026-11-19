"""Test process entry only. No runtime CLI switch exposes these controls."""

import json
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reproproof.research_runtime.contracts import canonical
from reproproof.research_runtime.process import Worker


def wait_forever():
    while True:
        time.sleep(0.2)


def main():
    mode = sys.argv[1]
    if mode == "guarded":
        work = Path(sys.argv[2])
        sys.argv = [sys.argv[0], str(work)]
        from reproproof.research_runtime.worker import main as worker

        if any(
            k in os.environ
            for k in (
                "DEEPSEEK_API_KEY",
                "DEEPSEEK_APIKEY",
                "LOCAL_VISION_API_KEY",
                "RUNTIME_PRIVATE_SENTINEL",
            )
        ):
            raise RuntimeError("Worker inherited provider configuration")

        def audit(event, args):
            if event in ("socket.connect", "socket.getaddrinfo", "os.system"):
                raise AssertionError("Worker performed unexpected external I/O")

        sys.addaudithook(audit)
        with patch("reproproof.planner.live_client", side_effect=AssertionError), patch(
            "reproproof.mcp_client.MCPHub.call_tool", side_effect=AssertionError
        ):
            return worker()
    elif mode == "renderer":
        marker = Path(sys.argv[2])
        sys.argv = [sys.argv[0], *sys.argv[3:]]
        from reproproof.paper_figures import worker
        import reproproof.paper_figures.render as render

        real = render.render

        def delay(*args, **kwargs):
            marker.write_text(str(os.getpid()))
            wait_forever()
            return real(*args, **kwargs)

        with patch.object(render, "render", delay):
            worker.main()
    elif mode == "worker":
        work = Path(sys.argv[2])
        sys.argv = [sys.argv[0], str(work)]
        from reproproof.research_runtime.worker import main as worker
        import reproproof.paper_figures.runner as runner

        real = runner.execute

        def delayed(command, *args, **kwargs):
            altered = [sys.executable, __file__, "renderer", str(work / "renderer.pid"), *command[3:]]
            return real(altered, *args, **kwargs)

        with patch.object(runner, "execute", delayed):
            return worker()
    else:
        from reproproof.research_runtime.store import Registry
        from reproproof.research_runtime.scheduler import schedule

        reg = Registry(sys.argv[2], "fixture")
        rid = sys.argv[3]
        sync = Path(sys.argv[4])

        def hook(stage, tid, aid):
            if tid == "T2" and stage == mode:
                (sync / "boundary").write_bytes(canonical(dict(pid=os.getpid(), attempt_id=aid, stage=stage)))
                while not (sync / "exit").exists():
                    time.sleep(0.02)
                os._exit(77)  # Real loss of scheduler process, including its SQLite connections.

        def factory(work):
            req = json.loads((work / "request.json").read_text(encoding="utf-8"))
            if mode == "slow_plot" and req["handler"] == "plot_table.v1":
                return Worker(work, [sys.executable, __file__, "worker", str(work)])
            if mode == "launched" and req["handler"] == "table_mean.v1":
                return Worker(work, [sys.executable, "-c", "import time;time.sleep(30)"])
            return Worker(work)

        result = schedule(reg, rid, worker_factory=factory, hook=hook)
        print(json.dumps(result))
        return int(result["status"] != "succeeded")


if __name__ == "__main__":
    raise SystemExit(main())
