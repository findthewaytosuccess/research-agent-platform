"""Normalize the public action union before binding parameters or dispatching any capability."""

from jsonschema import Draft202012Validator


class ContractError(ValueError):
    def __init__(self, field, message, allowed=()):
        super().__init__(message)
        self.detail = dict(field=field, message=message, allowed=sorted(allowed))


def normalize(raw, entries, papers):
    if not isinstance(raw, dict):
        raise ContractError("kind", "Expected an action object.")
    typed = "kind" in raw
    kind = raw.get("kind") if typed else raw.get("action")
    kinds = {"tool_call", "paper_search", "tool_discovery", "finish"}
    if not typed:
        kind = {
            "use": "tool_call",
            "search_papers": "paper_search",
            "search_catalog": "tool_discovery",
            "discover_tools": "tool_discovery",
            "finish": "finish",
        }.get(kind if isinstance(kind, str) else None)
    if not isinstance(kind, str) or kind not in kinds:
        raise ContractError(
            "kind", "A tool name or source ID is not an action kind.", kinds
        )
    if typed and (
        any(k in raw for k in ("id", "action", "paper_id"))
        or (kind != "tool_call" and "tool_id" in raw)
    ):
        raise ContractError(
            "kind", "Conflicting action discriminators or misplaced source ID.", kinds
        )
    out = dict(raw)
    if kind == "finish":
        out["action"] = "finish"
    elif kind == "tool_discovery":
        out.update(action="discover_tools")
    else:
        key = (
            "research.search"
            if kind == "paper_search"
            else raw.get("tool_id" if typed else "id")
        )
        if not isinstance(key, str) or key not in entries:
            raise ContractError(
                "tool_id", "The requested tool is unavailable in this scope.", entries
            )
        args = raw.get("arguments")
        if kind == "paper_search" and "query" in raw:
            args = {"query": raw["query"]}
        if typed and kind == "tool_call" and not isinstance(args, dict):
            raise ContractError(
                "arguments", "A typed tool call requires an arguments object."
            )
        if args is not None:
            if entries[key].get("kind") == "mcp":
                if not isinstance(args, dict):
                    raise ContractError("arguments", "MCP bindings require an object.")
                # Artifact references are resolved and validated against the registered schema before dispatch.
            else:
                validate_arguments(key, args, entries, papers)
        out.update(action="use", id=key)
        if args is not None:
            out["arguments"] = args
    return out


def validate_arguments(key, args, entries, papers):
    spec = entries[key]
    problem = next(Draft202012Validator(spec["input_schema"]).iter_errors(args), None)
    if problem:
        raise ContractError(
            "arguments." + ".".join(map(str, problem.path)), problem.message[:250]
        )
    if key in {"research.read", "research.acquire"}:
        ids = list(args["focus"]) if key == "research.read" else args["papers"]
        if not ids or any(i not in papers for i in ids):
            raise ContractError(
                "arguments.focus" if key == "research.read" else "arguments.papers",
                "Select a source present in this run.",
                papers,
            )
