"""MCP v1 SDK client: bounded sessions, explicit tool grants and secret isolation.

Supports standard stdio and Streamable HTTP transports, plus legacy SSE.
Tool annotations are untrusted descriptions, never permission grants.
"""
from contextlib import asynccontextmanager
from datetime import timedelta
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit


MAX_RESULT_BYTES = 1_000_000
MAX_ARGUMENT_BYTES = 128_000
MAX_CONFIG_BYTES = 128_000
NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
HEADER_NAME = re.compile(r"^[A-Za-z0-9-]{1,100}$")
TRANSPORTS = {"stdio", "streamable_http", "sse"}


class MCPError(ValueError):
    """A reviewable configuration, transport or tool-gate failure."""


def _encoded(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, TypeError):
        raise MCPError("MCP values must be finite JSON data") from None


def _text(value, label, maximum=4096):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or "\x00" in value:
        raise MCPError(f"{label} must be nonempty text, at most {maximum} characters")
    return value


def validate_config(data, root: Path):
    """Validate without resolving credential values; safe to call when saving config."""
    root = Path(root).resolve()
    if not isinstance(data, dict) or set(data) != {"version", "servers"} or type(data["version"]) is not int or data["version"] != 1:
        raise MCPError("MCP config requires version=1 and servers")
    if not isinstance(data["servers"], dict) or len(data["servers"]) > 16:
        raise MCPError("MCP config supports at most sixteen named servers")
    if len(_encoded(data)) > MAX_CONFIG_BYTES:
        raise MCPError("MCP config exceeds 128 KB")
    servers = {}
    common = {"transport", "enabled", "allowed_tools", "auto_tools", "timeout_seconds"}
    for name, spec in data["servers"].items():
        if not isinstance(name, str) or not NAME.fullmatch(name) or not isinstance(spec, dict):
            raise MCPError("server name/config is invalid")
        transport = spec.get("transport")
        if not isinstance(transport, str) or transport not in TRANSPORTS:
            raise MCPError("unsupported MCP transport")
        fields = common | ({"command", "args", "cwd", "env"} if transport == "stdio" else {"url", "headers"})
        if set(spec) - fields:
            raise MCPError("unknown MCP configuration fields")
        enabled = spec.get("enabled", False)
        if type(enabled) is not bool:
            raise MCPError("enabled must be boolean")
        seconds = spec.get("timeout_seconds", 20)
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0.5 <= seconds <= 120:
            raise MCPError("timeout_seconds must be between 0.5 and 120")
        normalized = {"transport": transport, "enabled": enabled, "timeout_seconds": seconds}
        for field in ("allowed_tools", "auto_tools"):
            names = spec.get(field, [])
            if not isinstance(names, list) or len(names) > 128 or any(not isinstance(n, str) or not NAME.fullmatch(n) for n in names) or len(names) != len(set(names)):
                raise MCPError(f"{field} must be a unique list of tool names")
            normalized[field] = names.copy()
        if not set(normalized["auto_tools"]) <= set(normalized["allowed_tools"]):
            raise MCPError("auto_tools must be a subset of allowed_tools")
        if transport == "stdio":
            normalized["command"] = _text(spec.get("command"), "command")
            args = spec.get("args", [])
            if not isinstance(args, list) or len(args) > 128 or any(not isinstance(a, str) or "\x00" in a or len(a) > 4096 for a in args):
                raise MCPError("args must be an array of bounded strings, not a shell command")
            normalized["args"] = args.copy()
            cwd = spec.get("cwd", "{root}")
            _text(cwd, "cwd")
            expanded = Path(cwd.replace("{root}", str(root)))
            if not expanded.is_absolute():
                expanded = root / expanded
            if not expanded.is_dir():
                raise MCPError("configured stdio cwd does not exist")
            normalized["cwd"] = cwd
            refs = spec.get("env", {})
            pattern = ENV_NAME
            destination = "env"
        else:
            url = _text(spec.get("url"), "url")
            parsed = urlsplit(url)
            try:
                host = parsed.hostname or ""
                loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
            except ValueError:
                loopback = False
            try:
                parsed.port
            except ValueError as exc:
                raise MCPError("invalid MCP URL port") from exc
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise MCPError("MCP URL needs HTTP(S) endpoint without credentials, query or fragment")
            if parsed.scheme == "http" and not loopback:
                raise MCPError("remote MCP endpoints require HTTPS; HTTP is permitted only on loopback")
            normalized["url"] = url
            refs = spec.get("headers", {})
            pattern = HEADER_NAME
            destination = "headers"
        if not isinstance(refs, dict) or len(refs) > 32 or any(not isinstance(k, str) or not pattern.fullmatch(k) or not isinstance(v, str) or not ENV_NAME.fullmatch(v) for k, v in refs.items()):
            raise MCPError(f"{destination} must map names to environment variable names, never literal credentials")
        normalized[destination] = dict(refs)
        servers[name] = normalized
    return {"version": 1, "servers": servers}


def load_config(path: Path, root: Path):
    path = Path(path)
    if not path.exists():
        return {"version": 1, "servers": {}}
    if not path.is_file() or path.stat().st_size > MAX_CONFIG_BYTES:
        raise MCPError("MCP config is absent or too large")
    return validate_config(json.loads(path.read_text(encoding="utf-8-sig")), root)


def write_config(path: Path, data, root: Path):
    normalized = validate_config(data, root)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
    return normalized


def _bounded(value):
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json", by_alias=True, exclude_none=True)
    if len(_encoded(value)) > MAX_RESULT_BYTES:
        raise MCPError("MCP response exceeds the 1 MB result budget")
    return value


def _local_schema(schema):
    """Only local JSON Schema references: validation must not make hidden requests."""
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key in {"$ref", "$dynamicRef", "$recursiveRef"} and (not isinstance(value, str) or not value.startswith("#")):
                raise MCPError("external JSON Schema references are not supported")
            _local_schema(value)
    elif isinstance(schema, list):
        for value in schema:
            _local_schema(value)


class MCPHub:
    def __init__(self, config_path: Path, root: Path):
        self.root = Path(root).resolve()
        self.config_path = Path(config_path).resolve()
        self.config = load_config(self.config_path, self.root)

    def describe(self):
        return {"version": 1, "servers": [{"name": name, "transport": spec["transport"], "enabled": spec["enabled"],
                "allowed_tools": spec["allowed_tools"], "auto_tools": spec["auto_tools"],
                "timeout_seconds": spec["timeout_seconds"],
                "credential_env_names": sorted(set(spec.get("env", {}).values()) | set(spec.get("headers", {}).values())),
                "credentials_ready": all(bool(os.getenv(k)) for k in [*spec.get("env", {}).values(), *spec.get("headers", {}).values()])}
                for name, spec in self.config["servers"].items()]}

    def _spec(self, server):
        spec = self.config["servers"].get(server)
        if not spec or not spec["enabled"]:
            raise MCPError("MCP server is not configured and enabled")
        return spec

    def _references(self, mapping):
        result = {}
        for target, source in mapping.items():
            value = os.getenv(source)
            if not value:
                raise MCPError("missing server credential/environment variable: " + source)
            if "\r" in value or "\n" in value or "\x00" in value:
                raise MCPError("configured environment/header value contains invalid controls")
            result[target] = value
        return result

    @asynccontextmanager
    async def _session(self, server, *, lifecycle_timeout=None):
        from contextlib import AsyncExitStack
        import anyio
        import httpx
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp.client.streamable_http import streamable_http_client
        from mcp.client.sse import sse_client
        spec = self._spec(server)
        seconds = spec["timeout_seconds"]
        body_error = None
        try:
            # The SDK owns initialize/initialized, request IDs, HTTP session and shutdown.
            with anyio.fail_after(seconds if lifecycle_timeout is None else lifecycle_timeout):
                async with AsyncExitStack() as stack:
                    if spec["transport"] == "stdio":
                        def expand(value):
                            return value.replace("{python}", sys.executable).replace("{root}", str(self.root))
                        command = expand(spec["command"])
                        if ("/" in command or "\\" in command) and not Path(command).is_absolute():
                            command = str(self.root / command)
                        cwd = Path(expand(spec["cwd"]))
                        if not cwd.is_absolute():
                            cwd = self.root / cwd
                        env = self._references(spec["env"])
                        # v1 SDK's get_default_environment is a restricted platform allowlist.
                        # No model/provider secrets are inherited unless explicitly mapped.
                        env.setdefault("PYTHONIOENCODING", "utf-8")
                        stderr = stack.enter_context(open(os.devnull, "w", encoding="utf-8"))
                        params = StdioServerParameters(command=command, args=[expand(a) for a in spec["args"]], env=env, cwd=cwd)
                        read, write = await stack.enter_async_context(stdio_client(params, errlog=stderr))
                    else:
                        headers = self._references(spec["headers"])
                        def client_factory(headers=None, timeout=None, auth=None):
                            return httpx.AsyncClient(headers=headers, timeout=timeout or httpx.Timeout(seconds), auth=auth,
                                                     follow_redirects=False, trust_env=False)
                        if spec["transport"] == "sse":
                            streams = await stack.enter_async_context(sse_client(spec["url"], headers=headers,
                                timeout=seconds, sse_read_timeout=seconds, httpx_client_factory=client_factory))
                        else:
                            http_client = await stack.enter_async_context(client_factory(headers=headers))
                            streams = await stack.enter_async_context(streamable_http_client(spec["url"], http_client=http_client))
                        read, write = streams[:2]
                    session = await stack.enter_async_context(ClientSession(read, write, read_timeout_seconds=timedelta(seconds=seconds)))
                    with anyio.fail_after(seconds):
                        initialized = await session.initialize()
                    try:
                        yield session, _bounded(initialized)
                    except BaseException as exc:
                        # AsyncExitStack/AnyIO may wrap a caller's application
                        # exception in ExceptionGroup while closing transports.
                        # Remember it so MCP cleanup never changes its meaning.
                        body_error = exc
                        raise
        except TimeoutError:
            if body_error is not None and not isinstance(body_error, anyio.get_cancelled_exc_class()):
                raise body_error
            raise MCPError(f"MCP operation timed out after {seconds:g} seconds") from None
        except MCPError:
            raise
        except Exception as exc:
            if body_error is not None and not isinstance(body_error, anyio.get_cancelled_exc_class()):
                raise body_error
            # Do not reflect remote error bodies, command lines, headers or environment values.
            message = "MCP transport/session failed: " + type(exc).__name__
            # Task-group wrappers can contain our bounded/validation errors.
            nested = list(getattr(exc, "exceptions", ()))
            while nested:
                item = nested.pop()
                if isinstance(item, MCPError):
                    raise item from None
                nested.extend(getattr(item, "exceptions", ()))
            raise MCPError(message) from None

    @asynccontextmanager
    async def connect(self, server, *, lifetime_seconds=300):
        """Keep one negotiated session for a complete tool loop, including state.

        Model deliberation does not consume the 20s operation budget. The whole
        context still has an explicit generous lifetime cap; operations retain
        the server's individual timeout. Use within one async task/event loop.
        """
        if type(lifetime_seconds) not in (int, float) or not math.isfinite(lifetime_seconds) or not 1 <= lifetime_seconds <= 600:
            raise MCPError("MCP session lifetime must be between 1 and 600 seconds")
        async with self._session(server, lifecycle_timeout=lifetime_seconds) as (session, initialized):
            bound = _BoundHub(self, server, session, initialized)
            try:
                yield MCPConnection(bound, server, initialized)
            finally:
                bound.active = False

    async def _pages(self, method, field):
        items, cursor, visited = [], None, set()
        for _ in range(8):
            response = _bounded(await method(cursor=cursor))
            items.extend(response.get(field, []))
            if len(items) > 256:
                raise MCPError("MCP discovery exceeds 256 entries")
            cursor = response.get("nextCursor")
            if not cursor:
                _bounded(items)
                return items
            if cursor in visited:
                raise MCPError("MCP pagination repeated a cursor")
            visited.add(cursor)
        raise MCPError("MCP discovery exceeds eight pages")

    async def inspect(self, server):
        started = time.perf_counter()
        async with self._session(server) as (session, initialized):
            capabilities = initialized.get("capabilities", {})
            tools = await self._pages(session.list_tools, "tools") if "tools" in capabilities else []
            resources = await self._pages(session.list_resources, "resources") if "resources" in capabilities else []
            templates = await self._pages(session.list_resource_templates, "resourceTemplates") if "resources" in capabilities else []
            prompts = await self._pages(session.list_prompts, "prompts") if "prompts" in capabilities else []
            spec = self._spec(server)
            for tool in tools:
                tool["allowed"] = tool["name"] in spec["allowed_tools"]
                tool["automatic_allowed"] = tool["name"] in spec["auto_tools"]
            return _bounded({"server": server, "protocol_version": initialized["protocolVersion"],
                             "server_info": initialized["serverInfo"], "capabilities": capabilities,
                             "tools": tools, "resources": resources, "resource_templates": templates,
                             "prompts": prompts, "elapsed_seconds": time.perf_counter() - started})

    async def call_tool(self, server, tool, arguments, automatic=False):
        from jsonschema import Draft202012Validator
        spec = self._spec(server)
        if type(automatic) is not bool or tool not in spec["allowed_tools"] or (automatic and tool not in spec["auto_tools"]):
            raise MCPError("MCP tool is not granted for this manual/automatic call")
        if not isinstance(arguments, dict) or len(_encoded(arguments)) > MAX_ARGUMENT_BYTES:
            raise MCPError("MCP arguments must be an object within 128 KB")
        started = time.perf_counter()
        async with self._session(server) as (session, initialized):
            tools = await self._pages(session.list_tools, "tools")
            definition = next((row for row in tools if row["name"] == tool), None)
            if definition is None:
                raise MCPError("MCP server did not advertise the requested tool")
            schema = definition.get("inputSchema", {})
            _local_schema(schema)
            try:
                Draft202012Validator.check_schema(schema)
                validator = Draft202012Validator(schema)
                problem = next(validator.iter_errors(arguments), None)
            except Exception:
                raise MCPError("MCP tool has an unsupported input JSON Schema") from None
            if problem:
                # Path is enough to fix a request; do not echo values into error logs.
                raise MCPError("MCP tool arguments violate inputSchema at " + ".".join(map(str, problem.absolute_path)))
            result = _bounded(await session.call_tool(tool, arguments))
            return _bounded({**result, "server": server, "tool": tool, "protocol_version": initialized["protocolVersion"],
                    "server_info": initialized["serverInfo"], "automatic": automatic,
                    "elapsed_seconds": time.perf_counter() - started})

    async def list_resources(self, server):
        async with self._session(server) as (session, _):
            return await self._pages(session.list_resources, "resources")

    async def list_prompts(self, server):
        async with self._session(server) as (session, _):
            return await self._pages(session.list_prompts, "prompts")

    async def read_resource(self, server, uri):
        from pydantic import AnyUrl
        _text(uri, "resource URI", 4096)
        async with self._session(server) as (session, initialized):
            result = _bounded(await session.read_resource(AnyUrl(uri)))
            return {**result, "server": server, "protocol_version": initialized["protocolVersion"]}

    async def get_prompt(self, server, name, arguments=None):
        _text(name, "prompt name", 100)
        if arguments is not None and (not isinstance(arguments, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in arguments.items()) or len(_encoded(arguments)) > MAX_ARGUMENT_BYTES):
            raise MCPError("prompt arguments must map string names to string values within 128 KB")
        async with self._session(server) as (session, initialized):
            result = _bounded(await session.get_prompt(name, arguments))
            return {**result, "server": server, "protocol_version": initialized["protocolVersion"]}


class _BoundHub(MCPHub):
    """Reuse the same validation/operation implementations without reconnecting."""
    def __init__(self, hub, server, session, initialized):
        self.root, self.config_path, self.config = hub.root, hub.config_path, hub.config
        self.bound_server, self.session, self.initialized = server, session, initialized
        self.active = True

    @asynccontextmanager
    async def _session(self, server, *, lifecycle_timeout=None):
        import anyio
        if not self.active or server != self.bound_server:
            raise MCPError("MCP connection is closed or belongs to another server")
        seconds = self._spec(server)["timeout_seconds"]
        try:
            with anyio.fail_after(seconds):
                yield self.session, self.initialized
        except TimeoutError:
            raise MCPError(f"MCP operation timed out after {seconds:g} seconds") from None
        except MCPError:
            raise
        except Exception as exc:
            raise MCPError("MCP session operation failed: " + type(exc).__name__) from None


class MCPConnection:
    """An active fixed-server session; use through MCPHub.connect()."""
    def __init__(self, hub, server, initialized):
        self._hub, self.server = hub, server
        self.protocol_version = initialized["protocolVersion"]
        self.server_info = initialized["serverInfo"]

    async def inspect(self):
        return await self._hub.inspect(self.server)

    async def call_tool(self, tool, arguments, automatic=False):
        return await self._hub.call_tool(self.server, tool, arguments, automatic)

    async def list_resources(self):
        return await self._hub.list_resources(self.server)

    async def list_prompts(self):
        return await self._hub.list_prompts(self.server)

    async def read_resource(self, uri):
        return await self._hub.read_resource(self.server, uri)

    async def get_prompt(self, name, arguments=None):
        return await self._hub.get_prompt(self.server, name, arguments)
