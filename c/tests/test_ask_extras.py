"""coli chat's figures in HTML pages and its MCP client."""
import json
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import ask          # noqa: E402
import ask_docs     # noqa: E402
import ask_mcp      # noqa: E402
from ask_common import ToolError   # noqa: E402

try:
    import matplotlib   # noqa: F401
except ImportError:
    matplotlib = None

TOOL = {"name": "echo", "description": "Say it back", "inputSchema": {
    "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}}

STDIO_SERVER = """
import json, sys
TOOL = %r
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    print("a log line that is not JSON", flush=True)
    result = {}
    if m["method"] == "tools/list":
        result = {"tools": [TOOL]}
    elif m["method"] == "tools/call":
        result = {"content": [{"type": "text", "text": m["params"]["arguments"]["text"]}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": result}), flush=True)
""" % TOOL


class Figures(unittest.TestCase):
    def page(self, content, resolve=None):
        return ask_docs.build("a.html", content, resolve=resolve).decode("utf-8")

    @unittest.skipUnless(matplotlib, "matplotlib is not installed")
    def test_charts_are_inside_the_page(self):
        for kind in ("bar", "line", "pie"):
            spec = {"type": kind, "title": "Cost $", "labels": ["Jan", "Feb"], "values": [1, 2]}
            page = self.page(f"# T\n\n```chart\n{json.dumps(spec)}\n```\n")
            self.assertIn('src="data:image/svg+xml;base64,', page)
            self.assertIn("img-src data:", page)
            self.assertNotIn("COLIBRIFIGURE", page)

    def test_a_bad_chart_is_explained(self):
        for bad in ("nope", '{"type":"bar","labels":["a"],"values":[1,2]}', '{"type":"x","labels":["a"],"values":[1]}',
                    '{"type":"bar","labels":["a"],"values":[1e999]}'):
            with self.assertRaises(ToolError):
                self.page(f"```chart\n{bad}\n```")

    @unittest.skipUnless(shutil.which("dot"), "Graphviz is not installed")
    def test_diagram(self):
        page = self.page('```diagram\nFolder -> Parts: read\nParts -> "x\\" [image=y] -> Database\n```')
        self.assertIn("data:image/svg+xml", page)

    def test_pictures_stay_inside_the_folder(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "a.png").write_bytes(b"\x89PNG fake")
            agent = ask.Agent.__new__(ask.Agent)
            agent.root = str(Path(root).resolve())
            self.assertIn("data:image/png", self.page('```image\n{"file":"a.png"}\n```', agent.path))
            with self.assertRaises(ToolError):
                self.page('```image\n{"file":"../../etc/passwd"}\n```', agent.path)

    def test_other_code_blocks_are_left_alone(self):
        self.assertIn("print", self.page("```python\nprint(1)\n```"))


class AutoMode(unittest.TestCase):
    def test_cd_into_the_folder_itself_is_allowed(self):
        root = "/home/u/my project"
        self.assertEqual(ask.auto_refusal(f'cd "{root}" && git status', root), "")
        self.assertEqual(ask.auto_refusal("cd /home/u/p/ && git add a", "/home/u/p"), "")

    def test_other_places_stay_refused(self):
        root = "/home/u/p"
        for command in ("cd /home/u/p-other && ls", "cd /home/u/p/.. && ls", "cd /etc && ls",
                        "cd /home/u/p && cat /etc/passwd", "cd /home/u/p && git push", "cd /home/u/p && rm a"):
            self.assertTrue(ask.auto_refusal(command, root), command)


class Handler(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Handler.seen.append(self.headers.get("Authorization"))
        if self.path == "/away":
            self.send_response(307)
            self.send_header("Location", "/mcp")
            self.end_headers()
            return
        if "id" not in message:
            self.send_response(202)
            self.end_headers()
            return
        result = {"tools": [TOOL]} if message["method"] == "tools/list" else {
            "content": [{"type": "text", "text": "over http"}]}
        body = "event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}) + "\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(body.encode())


class Mcp(unittest.TestCase):
    def hub(self, servers):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name, "mcp.json")
        path.write_text(json.dumps({"mcpServers": servers}))
        hub = ask_mcp.Hub(str(path))
        self.addCleanup(hub.close)
        return hub

    def test_stdio(self):
        hub = self.hub({"t": {"command": sys.executable, "args": ["-c", STDIO_SERVER], "allow": ["echo"]}})
        self.assertIn("t echo(text:string)", hub.describe("say"))
        self.assertEqual(hub.call("t", "echo", {"text": "hello"}), "hello")
        self.assertTrue(hub.may_run_alone("t", "echo"))
        self.assertFalse(hub.may_run_alone("t", "other"))
        with self.assertRaises(ToolError):
            hub.call("t", "other", {})

    def test_colibri_own_server(self):
        hub = self.hub({"colibri": {"command": sys.executable, "args": [str(HERE / "coli"), "mcp"]}})
        self.assertIn("colibri ", hub.describe())

    def test_http_and_no_redirect(self):
        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}"
        with mock.patch.dict("os.environ", {"T": "secret", "no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}):
            headers = {"Authorization": "Bearer ${T}"}
            hub = self.hub({"h": {"url": url + "/mcp", "headers": headers},
                            "moved": {"url": url + "/away", "headers": headers}})
            self.assertEqual(hub.call("h", "echo", {"text": "x"}), "over http")
            self.assertEqual(Handler.seen[-1], "Bearer secret")
            with self.assertRaisesRegex(ToolError, "307"):
                hub.tools("moved")

    def test_plain_http_elsewhere_is_refused(self):
        with self.assertRaisesRegex(ToolError, "https"):
            self.hub({"h": {"url": "http://example.com/mcp"}}).tools("h")

    def test_approval(self):
        with tempfile.TemporaryDirectory() as root:
            agent = ask.Agent.__new__(ask.Agent)
            agent.ui = mock.Mock()
            agent.mcp = mock.Mock()
            agent.mcp.call.return_value = "done"
            agent.auto = False
            agent.ui.confirm.return_value = False
            with self.assertRaisesRegex(ToolError, "refused"):
                agent.mcp_call("s", "t", "{}")
            agent.mcp.call.assert_not_called()
            agent.auto = True
            agent.mcp.may_run_alone.return_value = False
            with self.assertRaisesRegex(ToolError, "allow"):
                agent.mcp_call("s", "t")
            agent.mcp.may_run_alone.return_value = True
            self.assertIn("done", agent.mcp_call("s", "t", '{"a":1}'))


if __name__ == "__main__":
    unittest.main()
