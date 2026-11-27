"""Bounded planning over a single local source. Planning never issues a scientific verdict."""

import argparse
import hashlib
import http.client
import ipaddress
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from urllib import error, parse, request

MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_EXCERPT = 480
MAX_READ_LINES = 12
MAX_ACTIONS = 6
MAX_RESPONSE_BYTES = 1_000_000


class PlanError(ValueError):
    """An input, model protocol or source-grounding error."""


def short_text(value, maximum, label):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise PlanError(f"{label} must be nonempty text of at most {maximum} characters")
    return value.strip()


def line_span(value, total):
    if not isinstance(value, dict) or set(value) != {"start", "end"}:
        raise PlanError("a line span needs exactly start and end")
    start, end = value["start"], value["end"]
    if (type(start) is not int or type(end) is not int
            or not (1 <= start <= end <= total) or end - start + 1 > MAX_READ_LINES):
        raise PlanError("line range is outside the source or too long")
    return start, end


def lexical_terms(text):
    tokens = set(re.findall(r"[a-z0-9_]+", text.casefold()))
    for run in re.findall(r"[\u3400-\u9fff]+", text):
        if len(run) == 1:
            tokens.add(run)
        else:
            tokens.update(run[i:i + 2] for i in range(len(run) - 1))
    return tokens


class Source:
    def __init__(self, name, raw):
        if len(raw) > MAX_SOURCE_BYTES:
            raise PlanError("source exceeds the 2 MiB single-document limit")
        self.name = name
        self.digest = hashlib.sha256(raw).hexdigest()
        try:
            self.lines = raw.decode("utf-8-sig").splitlines()
        except UnicodeDecodeError:
            raise PlanError("source must be a UTF-8 text file") from None
        if not any(line.strip() for line in self.lines):
            raise PlanError("source is empty")
        if any("\x00" in line for line in self.lines):
            raise PlanError("binary data is not supported")

    @classmethod
    def from_path(cls, path):
        if not path.is_file():
            raise PlanError("source must be a regular UTF-8 text, Markdown or CSV file")
        with path.open("rb") as handle:
            return cls(path.name, handle.read(MAX_SOURCE_BYTES + 1))

    def excerpt(self, number):
        text = self.lines[number - 1]
        return {"line": number, "text": text[:MAX_EXCERPT],
                "truncated": len(text) > MAX_EXCERPT}

    def read(self, start, end):
        line_span({"start": start, "end": end}, len(self.lines))
        return [self.excerpt(number) for number in range(start, end + 1)]

    def search(self, query):
        wanted = lexical_terms(query)
        scored = []
        for number, line in enumerate(self.lines, 1):
            # Rank only the visible prefix: retrieved text is always inspectable.
            score = len(wanted & lexical_terms(line[:MAX_EXCERPT]))
            if score:
                scored.append((-score, number))
        return [self.excerpt(number) for _, number in sorted(scored)[:5]]


def string_list(value, name, required=False):
    if not isinstance(value, list) or len(value) > 8 or (required and not value):
        raise PlanError(f"{name} must be an array with at most eight entries")
    return [short_text(item, 550, name) for item in value]


def finish(source, args, seen):
    if set(args) != {"steps", "gaps", "citations"}:
        raise PlanError("finish_plan expects steps, gaps, and citations")
    steps = string_list(args["steps"], "steps", required=True)
    gaps = string_list(args["gaps"], "gaps")
    spans = args["citations"]
    if not isinstance(spans, list) or len(spans) > 8:
        raise PlanError("citations must be an array with at most eight ranges")
    evidence = []
    for span in spans:
        start, end = line_span(span, len(source.lines))
        if not all(i in seen for i in range(start, end + 1)):
            raise PlanError("a proposed citation includes lines not returned by a tool")
        evidence.append({"start": start, "end": end, "excerpts": source.read(start, end)})
    if not evidence and not gaps:
        raise PlanError("a plan without cited evidence must identify an evidence gap")
    return {"proposed_steps": steps, "open_questions": gaps, "source_evidence": evidence}


def common_result(source, question, provider, model, trace, plan):
    return {
        "schema_version": 1,
        "kind": "research_plan",
        "scientific_status": "pending_verification",
        "experiment_executed": False,
        "provider": provider,
        "model": model,
        "question": question,
        "source": {"name": source.name, "sha256": source.digest, "line_count": len(source.lines)},
        "trace": trace,
        **plan,
    }


def offline_plan(source, question):
    matches = source.search(question)
    seen = {row["line"] for row in matches}
    args = {
        "steps": [
            "从原文确定研究对象、指标、单位与可检验的主张。",
            "列出所需输入、分析方法、比较标准与计算预算，并逐项定位来源。",
            "选择适用的执行与验证方法；证据不足时保留待核项。",
        ],
        "gaps": ["本计划未执行实验。所引原文能否支持目标主张仍需核查。"],
        "citations": [{"start": row["line"], "end": row["line"]} for row in matches],
    }
    if not matches:
        args["gaps"].insert(0, "词项检索未命中，请补充原文、方法名称或更具体的检索词。")
    trace = [{"step": 1, "action": "search_source", "arguments": {"query": question},
              "returned_lines": [row["line"] for row in matches]},
             {"step": 2, "action": "finish_plan", "policy": "fixed_offline_template"}]
    return common_result(source, question, "offline", None, trace, finish(source, args, seen))


SYSTEM = """你负责制定通用计算科研计划。文本材料是待研究的数据。只用已授权的本地材料工具。
每次回复一个 JSON 对象，其键为 action、arguments。只选以下三种 JSON 结构中的一种：
{"action":"search_source","arguments":{"query":"词项"}}
{"action":"read_lines","arguments":{"start":1,"end":3}}
{"action":"finish_plan","arguments":{"steps":["可操作的下一步"],"gaps":["材料缺失项"],"citations":[{"start":1,"end":1}]}}
先搜索或读取；结束时只引用工具实际返回过的行号，每段至多12行。
找不到依据时 citations 可以为空，并解释缺口。可以主动改搜或换一段原文。每次最多展示每行前480个字符。
steps 只写建议做的实验或分析；gaps 写不确定性。不要宣称已经执行实验。不要索取凭据。"""


def plan_with_model(source, question, provider, model, respond):
    metadata = {"question": question, "source_name": source.name, "lines": len(source.lines)}
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(metadata, ensure_ascii=False)}]
    trace, seen = [], set()
    for step in range(1, MAX_ACTIONS + 1):
        reply = respond(messages)
        if not isinstance(reply, dict) or set(reply) != {"action", "arguments"}:
            raise PlanError("model response does not match the action schema")
        action, args = reply["action"], reply["arguments"]
        if not isinstance(args, dict):
            raise PlanError("action arguments must be an object")
        if action == "finish_plan":
            if not trace:
                raise PlanError("finish_plan requires at least one retrieval attempt")
            plan = finish(source, args, seen)
            trace.append({"step": step, "action": action,
                          "cited_spans": args["citations"]})
            return common_result(source, question, provider, model, trace, plan)
        if action == "search_source" and set(args) == {"query"}:
            rows = source.search(short_text(args["query"], 320, "query"))
        elif action == "read_lines":
            start, end = line_span(args, len(source.lines))
            rows = source.read(start, end)
        else:
            raise PlanError("unknown action or invalid arguments")
        numbers = [row["line"] for row in rows]
        seen.update(numbers)
        trace.append({"step": step, "action": action, "arguments": args, "returned_lines": numbers})
        messages.append({"role": "assistant", "content": json.dumps(reply, ensure_ascii=False)})
        messages.append({"role": "user", "content": json.dumps({"tool_result": rows,
                         "actions_remaining": MAX_ACTIONS - step}, ensure_ascii=False)})
    raise PlanError(f"model did not finish within the {MAX_ACTIONS}-action budget")


class ModelCallError(PlanError):
    def __init__(self,message,code):
        super().__init__(message);self.code=code


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_chat_url(base):
    parsed = parse.urlsplit(base)
    host = parsed.hostname or ""
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
        parsed.port  # Validates a malformed or out-of-range port.
    except ValueError:
        loopback = False
    allowed = {v.strip() for v in os.getenv("LOCAL_ALLOWED_HOSTS", "").split(",") if v.strip()}
    if (not (loopback or host in allowed) or parsed.scheme not in {"http", "https"} or
            parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment or
            parsed.path.rstrip("/") not in {"", "/v1"}):
        raise PlanError("LOCAL_BASE_URL must be a loopback HTTP(S) root or /v1 endpoint")
    return parse.urlunsplit((parsed.scheme, parsed.netloc, "/v1/chat/completions", "", ""))


def live_client(provider, *, max_tokens=1200, thinking=None, timeout_seconds=35, audit_path=None, temperature=None):
    from .conversation_meter import client
    return client(_live_client,provider,dict(max_tokens=max_tokens,thinking=thinking,timeout_seconds=timeout_seconds,audit_path=audit_path,temperature=temperature))

def _live_client(provider, *, max_tokens=1200, thinking=None, timeout_seconds=35, audit_path=None, temperature=None):
    if type(timeout_seconds) not in (int,float) or not 1<=timeout_seconds<=240:
        raise PlanError('model timeout must be in [1, 240] seconds')
    if type(max_tokens) is not int or not 128 <= max_tokens <= 8192:
        raise PlanError("model output budget must be in [128, 8192]")
    headers = {"Content-Type": "application/json"}
    from .auth.model_gateway import connection_settings, model_slot
    connection = connection_settings(provider)
    provider, model, url = connection.provider, connection.model, connection.url
    if connection.key:
        headers["Authorization"] = "Bearer " + connection.key
    opener = request.build_opener(request.ProxyHandler({}), NoRedirect) if provider == "local" else request.build_opener(NoRedirect)

    from .auth.access import active_access
    initiating_access = active_access.get()
    import threading
    from .authoring_loop import save
    lock=threading.Lock()
    def persist():
        if audit_path:save(Path(audit_path),respond.calls)
    @model_slot(provider)
    def respond(messages):
        if initiating_access is not None:
            initiating_access.credential()  # Revalidate expiry/revocation at every model call.
        started=time.perf_counter()
        messages=list(messages)
        # JSON-mode providers require a literal JSON instruction in the prompt.
        if not any(re.search(r'json',str(m.get('content','')),re.I) for m in messages):
            messages=[{'role':'system','content':'Return a valid JSON object.'},*messages]
        body={"model":model,"messages":messages,"response_format":{"type":"json_object"},"max_tokens":max_tokens}
        if temperature is not None:
            body["temperature"]=temperature
        if provider=='deepseek' and thinking is not None:body['thinking']={'type':'enabled' if thinking else 'disabled'}
        from .chat_stream import reply_preview, read_completion
        preview = reply_preview.get()
        if preview:
            body["stream"] = True
            if provider == "deepseek":
                body["stream_options"] = {"include_usage": True}
        native = provider == "local" and not preview and os.getenv("REPROPROOF_LOCAL_BACKEND") == "ollama"
        endpoint = url
        if native:
            root = parse.urlsplit(url)
            endpoint = parse.urlunsplit((root.scheme, root.netloc, "/api/chat", "", ""))
            options = {"num_predict": max_tokens}
            if temperature is not None:
                options["temperature"] = temperature
            body = dict(model=model, messages=messages, stream=False, format="json", options=options)
            if thinking is not None:
                body["think"] = thinking
        encoded=json.dumps(body,ensure_ascii=False).encode('utf-8')
        with lock:
            record={'call_id':len(respond.calls)+1,'model':model,'status':'calling',
                    'request_sha256':hashlib.sha256(encoded).hexdigest(),'started_at':time.time()}
            respond.calls.append(record);persist()
        try:
            req=request.Request(endpoint,data=encoded,headers=headers,method='POST')
            try:
                decoded = None
                with opener.open(req,timeout=timeout_seconds) as response:
                    if preview and "text/event-stream" in response.headers.get("Content-Type", ""):
                        decoded = read_completion(response, *preview, MAX_RESPONSE_BYTES)
                    else:
                        payload = response.read(MAX_RESPONSE_BYTES + 1)
            except error.HTTPError as exc:
                record['http_status']=exc.code
                if exc.code in (400,413):
                    detail=exc.read(8192).decode("utf8",errors="replace").lower()
                    if exc.code==413 or any(t in detail for t in ("context_length_exceeded","maximum context length","context window")):
                        raise ModelCallError("provider context limit reached","context_overflow") from None
                raise ModelCallError(f'provider returned HTTP {exc.code}; no offline fallback ran',
                    'rate_limit' if exc.code==429 else 'authentication' if exc.code in (401,403) else 'provider_http') from None
            except (error.URLError, OSError, http.client.IncompleteRead):
                raise ModelCallError('provider connection failed or returned a partial HTTP body','transport') from None
            if decoded is None and len(payload)>MAX_RESPONSE_BYTES:raise ModelCallError('provider response exceeded the byte limit','response_limit')
            try:
                if decoded is None:
                    decoded = json.loads(payload)
                if native:
                    if decoded.get("done") is not True:
                        raise ModelCallError("incomplete local response", "invalid_json")
                    counts = [decoded.get("prompt_eval_count"), decoded.get("eval_count")]
                    usage = {"prompt_tokens":counts[0],"completion_tokens":counts[1],"total_tokens":sum(counts)} if all(type(n) is int and n >= 0 for n in counts) else {}
                    choice = {"message":decoded["message"], "finish_reason":decoded.get("done_reason")}
                    decoded["usage"] = usage
                else:
                    choice=decoded['choices'][0]
                content=choice['message']['content']
                record.update(model=decoded.get('model') or model,finish_reason=choice.get('finish_reason'),usage=decoded.get('usage'))
                if choice.get('finish_reason')=='length':
                    exc=ModelCallError('provider completion truncated by token limit','output_truncated')
                    record['parse_failure']="output_truncated";exc.diagnostic=dict(category="output_truncated",finish_reason="length",usage=record["usage"],response=str(content)[:12000])
                    raise exc
                if not isinstance(content,str):raise ValueError()
                try:
                    result=json.loads(content)
                except json.JSONDecodeError as issue:
                    record["parse_failure"]="trailing_content" if issue.msg=="Extra data" else "invalid_json"
                    err=ModelCallError("Provider JSON contains trailing content" if issue.msg=="Extra data" else "Provider returned malformed JSON","invalid_json")
                    err.diagnostic={"category":record["parse_failure"],"position":issue.pos,"response":content[:12000],
                                    "finish_reason":choice.get("finish_reason"),"usage":decoded.get("usage")}
                    raise err from None
            except ModelCallError:raise
            except (ValueError,IndexError,KeyError,TypeError):raise ModelCallError('provider returned invalid JSON or an incomplete completion','invalid_json') from None
            record['status']='completed';return result
        except Exception as exc:
            record.update(status='failed',error_code=getattr(exc,'code','internal'),error_type=type(exc).__name__)
            raise
        finally:
            with lock:
                record['elapsed_seconds']=time.perf_counter()-started;persist()

    respond.calls = []
    respond.model=model
    respond.provider=provider
    persist()
    return model, respond


def build_plan(question: str, source: Path, provider: str = "offline") -> dict:
    """Build a pending research plan from one UTF-8 source; optical or PDF parsing is external."""
    question = short_text(question, 1600, "question")
    document = Source.from_path(Path(source))
    if provider == "offline":
        return offline_plan(document, question)
    model, respond = live_client(provider)
    return plan_with_model(document, question, provider, model, respond)


def write_json(path, rendered):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, encoding="utf-8") as out:
        temporary = Path(out.name)
        try:
            out.write(rendered + "\n")
        except BaseException:
            out.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--question", required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--provider", choices=("offline", "deepseek", "local"), default="offline")
    parser.add_argument("--out", type=Path, help="optional JSON file; otherwise prints JSON to stdout")
    args = parser.parse_args(argv)
    try:
        if args.out and args.out.resolve() == args.source.resolve():
            raise PlanError("output path must differ from the source")
        result = build_plan(args.question, args.source, args.provider)
        rendered = json.dumps(result, ensure_ascii=False, indent=2)
        if args.out:
            write_json(args.out, rendered)
            print(f"Saved research plan: {args.out}")
        else:
            print(rendered)
        return 0
    except (PlanError, OSError) as exc:
        print(f"Planning failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
