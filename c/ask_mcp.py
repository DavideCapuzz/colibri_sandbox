"""A small MCP client for coli chat: tools of other programs and services (GitHub, ...).

Servers come from ~/.config/colibri/mcp.json (or $COLIBRI_MCP_CONFIG), never from the folder
being worked on: a downloaded project must not be able to start programs.

    {"mcpServers": {
        "colibri": {"command": "python3", "args": ["/path/to/c/coli", "mcp"]},
        "github": {"url": "https://api.githubcopilot.com/mcp/",
                   "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"}}}}

A small model cannot hold the description of forty tools, so it gets two: mcp_tools looks
them up and mcp_call runs one. "allow": ["name", ...] on a server lets auto mode use those."""
import atexit
import json
import os
import queue
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request

from ask_common import ToolError, clip, tool

PROTOCOL = "2025-06-18"
TIMEOUT = 60
MAX_MESSAGE = 4_000_000
LIST_CHARS = 3500

MCP_TOOLS = [
    tool("mcp_tools", "List the tools of the connected services. query narrows the list.", [],
         query={"type": "string"}),
    tool("mcp_call", "Run one tool of a service. arguments is a JSON object.", ["server", "tool"],
         server={"type": "string"}, tool={"type": "string"}, arguments={"type": "string"}),
]


def config_path():
    return os.environ.get("COLIBRI_MCP_CONFIG") or os.path.join(
        os.path.expanduser("~"), ".config", "colibri", "mcp.json")


def expand(value):
    text = os.path.expandvars(str(value))
    if "${" in text:
        raise ToolError(f"an environment variable in {value!r} is not set")
    return text


def answer_of(message, number):
    """The result of request `number` when this message answers it, else None."""
    if not isinstance(message, dict) or message.get("id") != number or "method" in message:
        return None
    if "error" in message:
        error = message["error"]
        raise ToolError(f"the server answered: {error.get('message') if isinstance(error, dict) else error}")
    result = message.get("result")
    return result if isinstance(result, dict) else {}


class Stdio:
    def __init__(self, spec):
        command = [expand(spec["command"])] + [expand(a) for a in spec.get("args", [])]
        env = dict(os.environ, **{k: expand(v) for k, v in spec.get("env", {}).items()})
        try:
            self.process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as error:
            raise ToolError(f"the server did not start: {error}")
        self.lines = queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        while True:
            line = self.process.stdout.readline(MAX_MESSAGE)
            self.lines.put(line)
            if not line:
                return

    def write(self, message):
        try:
            self.process.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
            self.process.stdin.flush()
        except (OSError, ValueError):
            raise ToolError("the server stopped")

    def request(self, number, method, params):
        self.write({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        while True:
            try:
                line = self.lines.get(timeout=TIMEOUT)
            except queue.Empty:
                self.close()
                raise ToolError("the server did not answer in time")
            if not line:
                raise ToolError("the server stopped")
            try:
                message = json.loads(line)
            except ValueError:
                continue                                  # a log line on stdout
            if isinstance(message, dict) and "method" in message and "id" in message:
                reply = ({"result": {}} if message["method"] == "ping"
                         else {"error": {"code": -32601, "message": "not supported"}})
                self.write(dict(reply, jsonrpc="2.0", id=message["id"]))
                continue
            result = answer_of(message, number)
            if result is not None:
                return result

    def notify(self, method):
        self.write({"jsonrpc": "2.0", "method": method})

    def close(self):
        try:
            self.process.kill()
            self.process.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        for pipe in (self.process.stdin, self.process.stdout):
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None             # the token must not follow to another address


class Http:
    def __init__(self, spec):
        self.url = expand(spec["url"])
        parts = urllib.parse.urlsplit(self.url)
        if parts.scheme != "https" and not (parts.scheme == "http"
                                            and parts.hostname in ("127.0.0.1", "localhost", "::1")):
            raise ToolError("a server address must be https (http only on this computer)")
        self.headers = {k: expand(v) for k, v in spec.get("headers", {}).items()}
        self.session = None
        self.opener = urllib.request.build_opener(NoRedirect)

    def post(self, message, number):
        headers = dict(self.headers, **{"Content-Type": "application/json",
                                        "Accept": "application/json, text/event-stream",
                                        "MCP-Protocol-Version": PROTOCOL})
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        request = urllib.request.Request(self.url, json.dumps(message).encode("utf-8"), headers)
        try:
            with self.opener.open(request, timeout=TIMEOUT) as response:
                self.session = response.headers.get("Mcp-Session-Id") or self.session
                if number is None:
                    return None
                if "text/event-stream" in response.headers.get("Content-Type", ""):
                    return self.events(response, number)
                result = answer_of(json.loads(response.read(MAX_MESSAGE)), number)
        except urllib.error.HTTPError as error:
            hint = " (check the token)" if error.code in (401, 403) else ""
            raise ToolError(f"the server answered HTTP {error.code}{hint}")
        except (OSError, ValueError) as error:
            raise ToolError(f"cannot talk to the server: {error}")
        if result is None:
            raise ToolError("the server sent no answer")
        return result

    @staticmethod
    def events(response, number):
        data, size = [], 0
        while True:
            line = response.readline(MAX_MESSAGE)
            size += len(line)
            if size > MAX_MESSAGE:
                raise ToolError("the server's answer is too large")
            text = line.decode("utf-8", "replace").rstrip("\r\n")
            if text.startswith("data:"):
                data.append(text[5:].lstrip())
            elif not text and data:
                result = answer_of(json.loads("\n".join(data)), number)
                if result is not None:
                    return result
                data = []
            if not line:
                raise ToolError("the server closed without answering")

    def request(self, number, method, params):
        return self.post({"jsonrpc": "2.0", "id": number, "method": method, "params": params}, number)

    def notify(self, method):
        self.post({"jsonrpc": "2.0", "method": method}, None)

    def close(self):
        pass


class Hub:
    """The configured servers, each started when first used."""

    def __init__(self, path=None):
        self.path = path or config_path()
        self.servers, self.problem = {}, ""
        self.open, self.listed, self.number = {}, {}, 0
        atexit.register(self.close)
        try:
            with open(self.path, encoding="utf-8") as f:
                found = json.load(f)["mcpServers"]
            self.servers = {str(k): v for k, v in found.items()
                            if isinstance(v, dict) and ("command" in v or "url" in v)}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.problem = f"cannot read {self.path}: {error}"

    def send(self, link, method, params):
        self.number += 1
        return link.request(self.number, method, params)

    def link(self, name):
        if name not in self.servers:
            raise ToolError(f"no server {name!r}. Servers: {', '.join(self.servers)}")
        if name not in self.open:
            spec = self.servers[name]
            link = Http(spec) if "url" in spec else Stdio(spec)
            try:
                self.send(link, "initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                               "clientInfo": {"name": "coli-ask", "version": "1"}})
                link.notify("notifications/initialized")
            except ToolError:
                link.close()
                raise
            self.open[name] = link
        return self.open[name]

    def use(self, name, method, params):
        link = self.link(name)
        try:
            return self.send(link, method, params)
        except ToolError as error:
            if "server answered:" not in str(error):    # it is gone: start again next time
                link.close()
                self.open.pop(name, None)
            raise

    def tools(self, name):
        if name not in self.listed:
            found, cursor = [], None
            for _ in range(20):
                result = self.use(name, "tools/list", {"cursor": cursor} if cursor else {})
                found += [t for t in result.get("tools", []) if isinstance(t, dict) and t.get("name")]
                cursor = result.get("nextCursor")
                if not cursor:
                    break
            self.listed[name] = found
        return self.listed[name]

    def describe(self, query=""):
        words = str(query).lower().split()
        rows, errors = [], []
        for name in self.servers:
            try:
                tools = self.tools(name)
            except ToolError as error:
                errors.append(f"{name}: {error}")
                continue
            for one in tools:
                text = " ".join(str(one.get("description", "")).split())
                score = sum(w in f"{name} {one['name']} {text}".lower() for w in words)
                if words and not score:
                    continue
                schema = one.get("inputSchema") or {}
                required = schema.get("required", [])
                params = ", ".join(f"{k}{'' if k in required else '?'}:{v.get('type', 'any') if isinstance(v, dict) else 'any'}"
                                   for k, v in (schema.get("properties") or {}).items())
                rows.append((-score, f"{name} {one['name']}({params}) {text[:100]}"))
        rows.sort(key=lambda r: r[0])
        out, size = [], 0
        for _, row in rows:
            size += len(row) + 1
            if size > LIST_CHARS:
                out.append(f"({len(rows) - len(out)} more: narrow with a query)")
                break
            out.append(row)
        return "\n".join(out + errors) or "No tool matches."

    def may_run_alone(self, server, name):
        allow = self.servers.get(server, {}).get("allow")
        return isinstance(allow, list) and name in allow

    def call(self, server, name, arguments):
        if name not in {t["name"] for t in self.tools(server)}:
            raise ToolError(f"{server} has no tool {name}; look with mcp_tools")
        result = self.use(server, "tools/call", {"name": name, "arguments": arguments})
        text = "\n".join(str(part.get("text", "")) if part.get("type") == "text" else f"({part.get('type')} not shown)"
                         for part in result.get("content", []) if isinstance(part, dict))
        if not text and "structuredContent" in result:
            text = json.dumps(result["structuredContent"], ensure_ascii=False)
        if result.get("isError"):
            raise ToolError(clip(text or "the tool failed", 1500))
        return clip(text or "(no output)")

    def close(self):
        for link in self.open.values():
            link.close()
        self.open = {}
