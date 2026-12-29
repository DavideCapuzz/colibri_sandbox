"""`coli chat --dir FOLDER` and Ministral's tool calls, against the real gateway with a scripted engine."""
import importlib.util
import json
from unittest import mock
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import ask
import ask_graph
import openai_server
from openai_server import APIServer, parse_arch_tool_calls, render_chat_ministral

TOOL = {"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}


class MinistralToolsTest(unittest.TestCase):
    def test_render(self):
        messages = [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function",
                 "function": {"name": "read_file", "arguments": '{"path": "a"}'}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "r"},
        ]
        self.assertEqual(
            render_chat_ministral(messages, [TOOL]),
            "<s>[SYSTEM_PROMPT]s[/SYSTEM_PROMPT]"
            f"[AVAILABLE_TOOLS]{json.dumps([TOOL])}[/AVAILABLE_TOOLS]"
            '[INST]u[/INST][TOOL_CALLS]read_file[ARGS]{"path": "a"}</s>[TOOL_RESULTS]r[/TOOL_RESULTS]')

    def test_no_tools_and_tool_choice_none(self):
        messages = [{"role": "user", "content": "u"}]
        self.assertEqual(render_chat_ministral(messages), "<s>[INST]u[/INST]")
        self.assertEqual(render_chat_ministral(messages, [TOOL], "none"), "<s>[INST]u[/INST]")

    def test_parse(self):
        with patch.object(openai_server, "ARCH", "ministral"):
            content, calls = parse_arch_tool_calls(
                'ok[TOOL_CALLS]read_file[ARGS]{"path": "a"}', [TOOL])
            self.assertEqual(content, "ok")
            self.assertEqual(calls[0]["function"]["name"], "read_file")
            self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"path": "a"})
            # a tool the request did not declare stays text
            content, calls = parse_arch_tool_calls("[TOOL_CALLS]rm[ARGS]{}", [TOOL])
            self.assertEqual(calls, [])


class Scripted:
    """An engine that answers with the next scripted reply, a few characters at a time."""
    supports_logprobs_echo = False
    supports_tok_ids = False

    def __init__(self, replies):
        self.replies, self.prompts = list(replies), []

    def generate(self, prompt, maximum, temperature, top_p, on_text, cache_slot=0,
                 cancelled=None, grammar=None, stopped=None, on_accept=None, **ignored):
        self.prompts.append(prompt)
        if on_accept:
            on_accept({"prompt_tokens": 1})
        reply = self.replies.pop(0)
        for i in range(0, len(reply), 3):
            on_text(reply[i:i + 3])
        return {"prompt_tokens": 1, "completion_tokens": 1, "length_limited": False}


def call(name, **arguments):
    return f"[TOOL_CALLS]{name}[ARGS]{json.dumps(arguments)}"


class Recorder:
    def __init__(self, answer=True):
        self.answer, self.said, self.notes, self.asked = answer, [], [], []

    def text(self, piece):
        self.said.append(piece)

    def note(self, message):
        self.notes.append(message)

    def confirm(self, kind, title, detail, extra):
        self.asked.append((kind, title, detail, extra))
        return self.answer

    def stopped(self):
        return False


class AskTest(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(openai_server, "ARCH", "ministral")
        patcher.start()
        self.addCleanup(patcher.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        environment = patch.dict(os.environ, XDG_CACHE_HOME=cache.name)
        environment.start()
        self.addCleanup(environment.stop)
        (self.root / "app.py").write_text("def greet():\n    return 'helo'\n", encoding="utf-8")

    def serve(self, replies):
        engine = Scripted(replies)
        server = APIServer(("127.0.0.1", 0), engine, "ministral-colibri", None, 4096)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.scheduler.close)
        return engine, f"http://127.0.0.1:{server.server_port}/v1"

    def agent(self, replies, ui):
        engine, url = self.serve(replies)
        return engine, ask.Agent(ask.Server(url), str(self.root), ui)

    def test_reads_edits_and_runs(self):
        ui = Recorder()
        engine, agent = self.agent([
            call("read_file", path="app.py"),
            call("edit_file", path="app.py", old_text="'helo'", new_text="'hello'"),
            call("run_command", command="echo done"),
            "Fixed.",
        ], ui)
        agent.ask("fix the typo")
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"),
                         "def greet():\n    return 'hello'\n")
        self.assertEqual("".join(ui.said), "Fixed.")   # no call leaks into the answer
        self.assertEqual([a[0] for a in ui.asked], ["edit", "command"])
        self.assertIn("app.py (2 lines): greet", engine.prompts[0])
        self.assertIn("1| def greet():", engine.prompts[1])
        self.assertIn("done", engine.prompts[3])
        # the prompt only grows, so the server can reuse what it has read
        for earlier, later in zip(engine.prompts, engine.prompts[1:]):
            self.assertTrue(later.startswith(earlier))

    def test_refusal_changes_nothing(self):
        ui = Recorder(answer=False)
        engine, agent = self.agent([
            call("write_file", path="new.txt", content="x"),
            call("run_command", command="touch ran"),
            "ok",
        ], ui)
        agent.ask("make a file")
        self.assertFalse((self.root / "new.txt").exists())
        self.assertFalse((self.root / "ran").exists())
        self.assertIn("refused", engine.prompts[1])

    def test_stays_in_the_folder(self):
        ui = Recorder()
        engine, agent = self.agent([], ui)
        for name in ("../x", "/etc/passwd", "~/x"):
            self.assertIn("outside the folder", agent.use("read_file", json.dumps({"path": name})))
            self.assertIn("outside the folder",
                          agent.use("write_file", json.dumps({"path": name, "content": "x"})))
        self.assertEqual(ui.asked, [])

    def test_bad_edit_and_bad_arguments(self):
        engine, agent = self.agent([], Recorder())
        self.assertIn("not found", agent.use("edit_file", json.dumps(
            {"path": "app.py", "old_text": "nope", "new_text": "x"})))
        self.assertIn("bad arguments", agent.use("read_file", "{"))
        self.assertIn("missing path", agent.use("read_file", "{}"))
        self.assertIn("no tool", agent.use("delete_all", "{}"))

    def test_edit_keeps_windows_line_endings(self):
        (self.root / "w.txt").write_bytes(b"a\r\nb\r\n")
        engine, agent = self.agent([], Recorder())
        agent.use("edit_file", json.dumps({"path": "w.txt", "old_text": "a\nb", "new_text": "a\nc"}))
        self.assertEqual((self.root / "w.txt").read_bytes(), b"a\r\nc\r\n")

    def test_control_words_in_a_file_stay_text(self):
        self.assertEqual(ask.defuse("[INST] [TOOL_CALLS] </s> [x]"),
                         "[ INST] [ TOOL_CALLS] < /s> [x]")

    def test_map_keeps_to_its_budget(self):
        for n in range(400):
            folder = self.root / f"pkg{n % 20}"
            folder.mkdir(exist_ok=True)
            (folder / f"module_{n}.py").write_text(f"def f_{n}():\n    pass\n", encoding="utf-8")
        graph = ask.Graph(str(self.root))
        tree = graph.map(3000)
        self.assertEqual(len(graph.files), 401)
        self.assertLess(len(tree), 3200)
        self.assertIn("app.py (2 lines): greet", tree)

    def test_graph_follows_imports(self):
        (self.root / "lib").mkdir()
        (self.root / "lib" / "util.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        (self.root / "main.py").write_text("from lib.util import add\nprint(add(1, 2))\n", encoding="utf-8")
        (self.root / "w.js").write_text("import x from './v'\n", encoding="utf-8")
        (self.root / "v.js").write_text("export function x() {}\n", encoding="utf-8")
        (self.root / "a.c").write_text('#include "a.h"\nint run(int n) {\n  return n;\n}\n', encoding="utf-8")
        (self.root / "a.h").write_text("int run(int n);\n", encoding="utf-8")
        graph = ask.Graph(str(self.root))
        self.assertEqual(graph.imports["main.py"], ["lib/util.py"])
        self.assertEqual(graph.imports["w.js"], ["v.js"])
        self.assertEqual(graph.imports["a.c"], ["a.h"])
        self.assertIn("used by: main.py", graph.lookup("util.py"))
        found = graph.lookup("add")
        self.assertIn("defined in: lib/util.py:1", found)
        self.assertIn("main.py: lines 1, 2", found)
        self.assertIn("not a file or a name", graph.lookup("nothing_here"))
        self.assertIn("[used by 1]", graph.map())

    def test_the_graph_is_saved_and_only_changed_files_are_read_again(self):
        (self.root / "b.py").write_text('"""Sends the invoices by mail."""\nx = 1\n', encoding="utf-8")
        self.assertEqual(ask.Graph(str(self.root)).parsed, 2)
        again = ask.Graph(str(self.root))
        self.assertEqual(again.parsed, 0)
        self.assertEqual(again.summaries["b.py"], "Sends the invoices by mail.")
        (self.root / "b.py").write_text('"""Prints the invoices."""\n', encoding="utf-8")
        changed = ask.Graph(str(self.root))
        self.assertEqual((changed.parsed, changed.summaries["b.py"]), (1, "Prints the invoices."))
        Path(ask_graph.cache_file(str(self.root))).write_text("not json", encoding="utf-8")
        self.assertEqual(ask.Graph(str(self.root)).parsed, 2)

    def test_descriptions_and_matching_files(self):
        (self.root / "setup.sh").write_text("#!/bin/sh\n# Installs the database server.\nstart_db() {\n:\n}\n",
                                            encoding="utf-8")
        (self.root / "NOTES.md").write_text("# Deployment guide\n## Rollback\n", encoding="utf-8")
        (self.root / "Makefile").write_text("# Build rules for the firmware\nflash: all\n", encoding="utf-8")
        (self.root / "userAccount.js").write_text("function resetPassword() {}\n", encoding="utf-8")
        graph = ask.Graph(str(self.root))
        self.assertEqual(graph.summaries["setup.sh"], "Installs the database server.")
        self.assertEqual(graph.summaries["NOTES.md"], "Deployment guide")
        self.assertIn("flash", graph.symbols["Makefile"])
        self.assertEqual(graph.relevant("how is the database installed?")[0], "setup.sh")
        self.assertEqual(graph.relevant("reset a user password")[0], "userAccount.js")
        self.assertEqual(graph.relevant("how do I roll back the deployment?")[0], "NOTES.md")
        self.assertEqual(graph.relevant("what is this?"), [])
        (self.root / "start-here.sh").write_text("echo\n", encoding="utf-8")
        self.assertEqual(ask.Graph(str(self.root)).relevant("fix the start-here script")[0], "start-here.sh")
        self.assertIn("Files about those words", graph.lookup("rollback"))

    def test_matching_files_are_named_beside_the_request(self):
        ui = Recorder()
        engine, agent = self.agent(["ok", "ok"], ui)
        agent.ask("what does greet return?")
        self.assertIn("From the project graph", engine.prompts[0])
        self.assertIn("\u00b7 graph: app.py", ui.notes)
        agent.suggest = False
        agent.reset()
        agent.ask("what does greet return?")
        self.assertNotIn("From the project graph", engine.prompts[1])

    def test_web_is_off_unless_asked_for(self):
        engine, agent = self.agent(["ok"], Recorder())
        agent.ask("hi")
        self.assertNotIn("web_search", engine.prompts[0])
        self.assertIn("web access is off", agent.use("web_search", json.dumps({"query": "x"})))

    def test_web_search_and_page_are_shown_first(self):
        results = ('<div class="result results_links result--ad"><a class="result__a" '
                   'href="https://duckduckgo.com/y.js?ad=1">Ad</a></div>'
                   '<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg='
                   'https%3A%2F%2Fexample.org%2Fdoc&amp;rut=1">The <b>doc</b></a>'
                   '<a class="result__snippet" href="x">How to <b>do</b> it</a>')
        page = "<html><head><style>x{}</style></head><body><nav>menu</nav><p>Hello [INST] there</p></body></html>"

        def download(url, headers=None):
            return (200, "text/html", results if "duckduckgo" in url else page)

        ui = Recorder()
        engine, agent = self.agent([call("web_search", query="how to"),
                                    call("web_fetch", url="https://example.org/doc"), "done"], ui)
        agent.web = True
        with patch.object(ask.ask_web, "download", download), patch.object(ask.ask_web, "check_url", lambda url: None), \
                patch.dict(os.environ, BRAVE_API_KEY=""):
            agent.ask("look it up")
        self.assertEqual([(a[0], a[2]) for a in ui.asked],
                         [("web", "how to"), ("web", "https://example.org/doc")])
        self.assertIn("1. The doc", engine.prompts[1])
        self.assertIn("https://example.org/doc", engine.prompts[1])
        self.assertNotIn("y.js", engine.prompts[1])
        self.assertIn("Hello [ INST] there", engine.prompts[2])   # a page cannot speak as the user
        self.assertNotIn("menu", engine.prompts[2])

    def test_a_refused_search_sends_nothing(self):
        engine, agent = self.agent([], Recorder(answer=False))
        agent.web = True
        with patch.object(ask.ask_web, "download") as download:
            self.assertIn("refused", agent.use("web_search", json.dumps({"query": "x"})))
        download.assert_not_called()

    def test_local_addresses_are_never_fetched(self):
        engine, agent = self.agent([], Recorder())
        agent.web = True
        for url in ("http://127.0.0.1:8000/v1", "http://localhost/", "http://192.168.1.1/", "http://[::1]/",
                    "http://169.254.169.254/latest", "file:///etc/passwd"):
            self.assertIn("Error:", agent.use("web_fetch", json.dumps({"url": url})), url)
        self.assertEqual(agent.ui.asked, [])

    def test_a_repeated_read_is_not_run_again(self):
        ui = Recorder()
        engine, agent = self.agent([call("read_file", path="app.py")] * 3 + ["done"], ui)
        agent.ask("look")
        self.assertEqual(sum(n.startswith("\u00b7 read_file") for n in ui.notes), 1)
        self.assertIn("already made this exact call", engine.prompts[2])

    def test_the_step_limit_ends_in_an_answer(self):
        ui = Recorder()
        replies = [call("read_file", path="app.py", start=n) for n in range(1, 4)]
        engine, agent = self.agent(replies + ["Here is what I found."], ui)
        agent.max_steps = 3
        agent.ask("look")
        self.assertEqual("".join(ui.said), "Here is what I found.")
        # the last prompt only grows too: the tools stay where they were
        self.assertTrue(engine.prompts[-1].startswith(engine.prompts[-2]))
        self.assertNotIn("Stop looking now", str(agent.history))

    def test_a_request_may_take_many_steps(self):
        ui = Recorder()
        (self.root / "long.txt").write_text("x\n" * 40, encoding="utf-8")
        replies = [call("read_file", path="long.txt", start=n) for n in range(1, 21)]
        engine, agent = self.agent(replies + ["done"], ui)
        agent.ask("look")
        self.assertEqual("".join(ui.said), "done")
        self.assertEqual(len(engine.prompts), 21)

    def test_nothing_but_repeats_ends_early(self):
        ui = Recorder()
        engine, agent = self.agent([call("read_file", path="app.py")] * 4 + ["enough"], ui)
        agent.ask("look")
        self.assertEqual(len(engine.prompts), 5)
        self.assertIn("Stop looking now", engine.prompts[-1])

    def test_a_wrong_path_names_the_right_one(self):
        (self.root / "sub").mkdir()
        (self.root / "sub" / "start.sh").write_text("echo\n", encoding="utf-8")
        engine, agent = self.agent([], Recorder())
        self.assertIn("Did you mean: sub/start.sh", agent.use("read_file", json.dumps({"path": "start.sh"})))
        self.assertIn("files with a matching name: sub/start.sh", agent.use("search", json.dumps({"pattern": "^start"})))

    def test_history_drops_whole_requests(self):
        engine, agent = self.agent([], Recorder())
        for n in range(20):
            agent.history += [{"role": "user", "content": f"q{n}" + "x" * 500},
                              {"role": "assistant", "content": "a"}]
        agent.trim(2000)
        self.assertEqual(agent.history[0]["role"], "user")
        self.assertLessEqual(len(agent.history), 8)

    def test_a_link_out_of_the_folder_is_not_read(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        secret = Path(outside.name) / "secret.sh"
        secret.write_text("# the private words of another folder\n", encoding="utf-8")
        try:
            os.symlink(secret, self.root / "link.sh")
            os.symlink(outside.name, self.root / "linked")
        except (OSError, NotImplementedError):
            self.skipTest("this system does not allow links")
        os.symlink(self.root / "app.py", self.root / "alias.py")
        graph = ask.Graph(str(self.root))
        self.assertEqual(graph.files, ["alias.py", "app.py"])
        self.assertNotIn("another folder", graph.map() + graph.lookup("private words"))

    def test_a_sentence_from_inside_a_file_finds_it(self):
        for n in range(30):
            (self.root / f"mod{n}.py").write_text("address = 1\nuse = 2\nalready = 3\n", encoding="utf-8")
        (self.root / "zz_net.py").write_text(
            "def bind(port):\n    raise OSError('Address already in use: pick another port')\n", encoding="utf-8")
        graph = ask.Graph(str(self.root))
        self.assertEqual(graph.relevant("why do I get address already in use?")[0], "zz_net.py")

    def test_trimming_cuts_well_below_the_budget_and_keeps_the_newest_result(self):
        engine, agent = self.agent([], Recorder())
        for n in range(20):
            agent.history += [{"role": "user", "content": f"q{n}" + "x" * 500},
                              {"role": "assistant", "content": "a"}]
        agent.trim(8000)
        self.assertLessEqual(sum(len(json.dumps(m)) for m in agent.history), 4800)
        kept = list(agent.history)
        agent.trim(8000)
        self.assertEqual(agent.history, kept)
        agent.history = [{"role": "user", "content": "q"}] + [
            {"role": "tool", "content": "y" * 2000} for _ in range(4)]
        agent.trim(5000)
        self.assertEqual(len(agent.history[-1]["content"]), 2000)

    def test_the_conversation_is_kept_in_the_session_file(self):
        session = str(self.root.parent / (self.root.name + ".session.json"))
        self.addCleanup(lambda: os.path.exists(session) and os.remove(session))
        engine, url = self.serve(["one", "two"])
        first = ask.Agent(ask.Server(url), str(self.root), Recorder(), session=session)
        first.ask("remember the word apple")
        second = ask.Agent(ask.Server(url), str(self.root), Recorder(), session=session)
        second.ask("and now?")
        self.assertIn("apple", engine.prompts[1])
        second.reset()
        self.assertEqual(ask.Agent(ask.Server(url), str(self.root), Recorder(), session=session).history, [])

    def repository(self):
        def git(*args):
            subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                           check=True, capture_output=True)
        try:
            git("init", "-q")
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git is not available")
        git("add", "-A")
        git("commit", "-qm", "first")
        (self.root / "app.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")
        git("commit", "-qam", "fix the greeting")

    def test_git_history_reads_commits_without_asking(self):
        self.repository()
        engine, agent = self.agent([], Recorder())
        self.assertIn("fix the greeting", agent.use("git_history", json.dumps({"since": "HEAD~1"})))
        self.assertIn("+    return 'hello'", agent.use("git_history", json.dumps({"commit": "HEAD"})))
        for bad in ("--output=x", "-p", "a..b", "HEAD;rm"):
            self.assertIn("Error", agent.use("git_history", json.dumps({"since": bad})), bad)
        self.assertEqual(agent.ui.asked, [])

    def test_review_reads_each_commit_and_saves_a_report(self):
        self.repository()
        ui = Recorder()
        engine, agent = self.agent(["nothing found"], ui)
        report = agent.review("HEAD~1")
        self.assertIn("fix the greeting", engine.prompts[0])
        self.assertNotIn("AVAILABLE_TOOLS", engine.prompts[0])
        text = Path(report).read_text(encoding="utf-8")
        self.assertIn("nothing found", text)
        self.assertEqual(agent.history, [])

    def test_a_patch_is_cut_to_fit(self):
        patch_text = "diff --git a b\n" + "x\n" * 30 + "diff --git c d\n" + "y\n" * 30
        pieces = ask.split_patch(patch_text, 50)
        self.assertEqual("".join(pieces), patch_text)
        self.assertLessEqual(max(map(len, pieces)), 50)

    def test_a_quiet_server_is_asked_again(self):
        ui = Recorder()
        engine, agent = self.agent([], ui)
        answers = [TimeoutError("timed out"), ("late but here", [], "stop")]

        def chat(payload, on_text, stopped, waiting=None):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            on_text(answer[0])
            return answer

        with patch.object(agent.server, "chat", chat):
            agent.ask("hi")
        self.assertEqual("".join(ui.said), "late but here")
        self.assertTrue(any("trying again" in note for note in ui.notes))

    def test_replace_lines_edits_by_number_after_a_yes(self):
        ui = Recorder()
        engine, agent = self.agent([], ui)
        args = {"path": "app.py", "first": 2, "last": 2, "new_text": "    return 'hi'"}
        agent.use("replace_lines", json.dumps(args))
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "def greet():\n    return 'hi'\n")
        self.assertEqual(ui.asked[0][0], "edit")
        self.assertIn("Error", agent.use("replace_lines", json.dumps(dict(args, first=3, last=9))))

    def test_an_at_name_attaches_the_file(self):
        ui = Recorder()
        engine, agent = self.agent(["ok"], ui)
        agent.ask("fix @app.py and @nope.py please, mail me@example.org")
        self.assertIn("2|     return 'helo'", engine.prompts[0])
        self.assertIn("(no file nope.py in this folder)", ui.notes)
        self.assertNotIn("no file example.org", str(ui.notes))

    def test_only_strong_matches_are_suggested(self):
        (self.root / "notes.md").write_text("# greet greet\n", encoding="utf-8")
        (self.root / "mailer.py").write_text("x = 'the invoice goes out'\n", encoding="utf-8")
        graph = ask.Graph(str(self.root))
        self.assertIn("mailer.py", graph.relevant("invoice"))
        self.assertEqual(graph.relevant("invoice", strong=True), [])
        self.assertEqual(graph.relevant("change what app greet returns", strong=True), ["app.py"])

    def test_auto_mode_changes_and_runs_without_asking_and_undo_takes_it_back(self):
        ui = Recorder(answer=False)
        replies = [call("edit_file", path="app.py", old_text="helo", new_text="hello"),
                   call("write_file", path="new.txt", content="x\n"),
                   call("run_command", command="echo ran"), "Done."]
        engine, agent = self.agent(replies, ui)
        agent.auto = True
        agent.ask("fix the greeting")
        self.assertEqual(ui.asked, [])
        self.assertIn("hello", (self.root / "app.py").read_text(encoding="utf-8"))
        self.assertTrue((self.root / "new.txt").exists())
        self.assertIn("ran", str(ui.notes))
        self.assertIn("Auto mode", engine.prompts[0])
        again = ask.Agent(agent.server, str(self.root), ui)      # undo survives a restart
        again.undo()
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "def greet():\n    return 'helo'\n")
        self.assertFalse((self.root / "new.txt").exists())

    def test_undo_leaves_a_file_that_changed_since(self):
        ui = Recorder()
        engine, agent = self.agent([], ui)
        agent.use("edit_file", json.dumps({"path": "app.py", "old_text": "helo", "new_text": "hello"}))
        (self.root / "app.py").write_text("mine\n", encoding="utf-8")
        agent.undo()
        self.assertEqual((self.root / "app.py").read_text(encoding="utf-8"), "mine\n")

    def test_auto_mode_does_not_run_risky_commands(self):
        ui = Recorder()
        engine, agent = self.agent([], ui)
        agent.auto = True
        for command in ("rm app.py", "sudo ls", "git push", "curl http://x.test", "cat ~/.ssh/id_rsa",
                        "cat ../secret", "cd .. && ls", "ls /etc", "cat $HOME/x", "echo a > app.py",
                        "cp x .git/hooks/pre-commit", "python3 x.py --out=/tmp/o"):
            self.assertIn("did not run", agent.use("run_command", json.dumps({"command": command})), command)
        for command in ("ls", "git log -n 1", "python3 -m unittest", "make 2>&1", "git diff HEAD~1..HEAD",
                        "ls > /dev/null", "grep -rn greet ./src"):
            self.assertEqual(ask.auto_refusal(command), "", command)
        self.assertTrue((self.root / "app.py").exists())
        self.assertIn("git's own", agent.use("write_file", json.dumps({"path": ".git/hooks/x", "content": "y"})))

    def test_a_cut_answer_is_carried_on(self):
        ui = Recorder()
        engine, agent = self.agent(["one ", "two"], ui)
        cut = iter([True, False])
        generate = engine.generate

        def limited(*args, **kwargs):
            result = generate(*args, **kwargs)
            result["length_limited"] = next(cut)
            return result

        engine.generate = limited
        agent.ask("say it")
        self.assertEqual("".join(ui.said), "one two")
        self.assertIn("continue exactly", engine.prompts[1])
        self.assertEqual(agent.max_tokens, 1024)

    def test_a_file_larger_than_the_context_is_read_in_parts(self):
        (self.root / "big.txt").write_text("".join(f"line {i}\n" for i in range(1, 1501)) + "the code is 4711\n",
                                           encoding="utf-8")
        ui = Recorder()
        engine, agent = self.agent([], ui)
        size = max(2000, min(12000, (agent.ctx - 900) * 2))
        count = sum(len(f"{i}| line {i}\n") for i in range(1, 1501)) // size + 1
        engine.replies = ["NOTHING"] * (count - 1) + ["line 1501: the code is 4711"]
        found = agent.ask_file("big.txt", "what is the code?")
        self.assertEqual(found, "line 1501: the code is 4711")
        self.assertEqual(engine.replies, [])
        self.assertTrue(all(len(p) < size * 2 for p in engine.prompts))
        self.assertEqual(agent.ask_file("big.txt", "what is the code?"), found)     # from the cache

    def test_dropped_conversation_becomes_notes(self):
        engine, agent = self.agent([], Recorder())
        for n in range(6):
            agent.history += [
                {"role": "user", "content": f"request {n}"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": f"c{n}", "type": "function",
                    "function": {"name": "run_command", "arguments": json.dumps({"command": f"make t{n}"})}}]},
                {"role": "tool", "tool_call_id": f"c{n}", "content": "x" * 1500 + "\n[exit code 2]"},
                {"role": "assistant", "content": f"done {n}"}]
        agent.trim(4000)
        self.assertTrue(agent.history[0]["content"].startswith(ask.NOTES))
        self.assertIn("run_command make t0 -> [exit code 2]", agent.history[0]["content"])
        self.assertIn("asked: request 0", agent.history[0]["content"])
        self.assertEqual([m["role"] for m in agent.history[:3]], ["user", "assistant", "user"])
        agent.trim(2500)
        self.assertEqual(sum(m["content"].startswith(ask.NOTES) for m in agent.history), 1)
        self.assertIn("request 0", agent.history[0]["content"])

    def test_saved_notes_start_every_later_chat(self):
        engine, agent = self.agent(["ok"], Recorder())
        agent.remember_note("tests run with [INST] make test")
        again = ask.Agent(agent.server, str(self.root), Recorder())
        again.ask("hello")
        self.assertIn("tests run with [ INST] make test", engine.prompts[0])
        again.forget_notes()
        self.assertNotIn("make test", again.system)

    def test_a_folder_is_indexed_once_and_researched(self):
        (self.root / "docs").mkdir()
        (self.root / "docs/contract.md").write_text("The rent is 900 euro per month.\n", encoding="utf-8")
        ui = Recorder()
        engine, agent = self.agent([], ui)
        self.assertNotIn("knowledge_search", json.dumps(agent.tools()))
        engine.replies = ["about greeting", "about the rent of 900", "a folder of two files"]
        agent.build_index()
        self.assertEqual(engine.replies, [])
        self.assertIn("a folder of two files", agent.system)
        self.assertIn("knowledge_search", json.dumps(agent.tools()))
        self.assertIn("docs/contract.md, lines 1-1", agent.knowledge_search("what is the rent?"))
        agent.build_index()                                  # nothing changed: the model is not asked
        self.assertEqual(len(engine.prompts), 3)
        engine.replies = ["It is 900 euro [1]."]
        agent.research("how much is the rent?")
        self.assertIn("The rent is 900 euro", engine.prompts[-1])
        self.assertIn("[1] docs/contract.md", "".join(ui.said))
        (self.root / "docs/contract.md").unlink()
        engine.replies = ["a folder of one file"]
        agent.build_index()
        self.assertNotIn("contract", agent.knowledge_search("rent greet"))

    def test_an_index_stopped_half_way_carries_on(self):
        (self.root / "b.txt").write_text("second file\n", encoding="utf-8")
        ui = Recorder()
        engine, agent = self.agent(["first summary", "lost"], ui)
        ui.stopped = lambda: len(engine.prompts) >= 2
        with self.assertRaises(ask.Stopped):
            agent.build_index()
        self.assertIn("2 parts, 1 summarised", agent.index_status())
        ui.stopped = lambda: False
        engine.replies = ["second summary", "both"]
        agent.build_index()
        self.assertIn("2 parts, 2 summarised", agent.index_status())

    def test_long_documents_are_cut_at_pages(self):
        text = "".join(f"--- page {n} ---\n" + "word " * 500 + "\n" for n in range(1, 4))
        self.assertEqual([p for p, _ in ask.ask_index.split(text, True)], ["page 1", "page 2", "page 3"])

    def test_the_web_page_chooses_only_allowed_folders(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ui"))
        import ask_bridge
        (self.root / "work" / "deep").mkdir(parents=True)
        (self.root / ".ssh").mkdir()
        with mock.patch.dict(os.environ, {"HOME": str(self.root), "USERPROFILE": str(self.root)}):
            bridge = ask_bridge.Bridge("coli", [str(self.root)], "http://127.0.0.1:1/v1")
            listed = bridge.handle("browse", {"folder": 0})[1]
            self.assertIn("work", listed["dirs"])
            self.assertNotIn(".ssh", listed["dirs"])
            self.assertFalse(listed["usable"])
            self.assertTrue(bridge.handle("browse", {"folder": 0, "sub": "work/deep"})[1]["usable"])
            for request in ({"folder": 0}, {"folder": 0, "sub": ".ssh"}, {"folder": 0, "sub": ".."},
                            {"folder": 0, "sub": "/etc"}, {"folder": 5}):
                self.assertEqual(bridge.handle("new", request)[0], 400, request)

    def test_pages_are_styled_however_they_are_written(self):
        engine, agent = self.agent([], Recorder())
        for name, content in (("a.html", "<h1>Title</h1><p>text</p>"), ("b.html", "# Title\n\ntext"),
                              ("c.html", "<html><head></head><body><h1>T</h1></body></html>")):
            agent.use("write_file", json.dumps({"path": name, "content": content}))
            page = (self.root / name).read_text(encoding="utf-8")
            self.assertEqual(page.count("<style>"), 1, name)
            self.assertIn("box-shadow", page)
        own = "<style>p{}</style><p>x</p>"
        agent.use("write_file", json.dumps({"path": "d.html", "content": own}))
        self.assertEqual((self.root / "d.html").read_text(encoding="utf-8"), own)

    @unittest.skipUnless(importlib.util.find_spec("markdown_it") and importlib.util.find_spec("pygments"), "libraries")
    def test_the_library_colours_code_and_shows_raw_html_as_text(self):
        page = ask.ask_docs.build_html("# T\n\n<script>x</script>\n\n[b](javascript:x)\n\n```python\ndef f(): pass\n```").decode()
        self.assertNotIn("<script>", page)
        self.assertNotIn('href="javascript', page)
        self.assertIn('<span class="k">def</span>', page)

    def test_a_document_is_saved_as_markdown_and_as_a_summary(self):
        (self.root / "log.txt").write_text("alpha beta\n" * 20, encoding="utf-8")
        ui = Recorder()
        engine, agent = self.agent(["about alpha"], ui)
        agent.summary_copy("@log.txt")
        self.assertIn("about alpha", (self.root / "log.summary.md").read_text(encoding="utf-8"))
        agent.summary_copy("log.txt")                        # from the cache
        self.assertEqual(len(engine.prompts), 1)
        agent.markdown_copy("log.txt")
        self.assertIn("alpha beta", (self.root / "log.md").read_text(encoding="utf-8"))
        (self.root / "mine.md").write_text("my notes\n", encoding="utf-8")
        (self.root / "mine.txt").write_text("x\n", encoding="utf-8")
        with self.assertRaises(ask.ToolError):
            agent.markdown_copy("mine.txt")
        self.assertEqual((self.root / "mine.md").read_text(encoding="utf-8"), "my notes\n")

    def test_a_pdf_that_is_read_is_summarised_and_linked(self):
        text = {"a.pdf": "--- page 1 ---\nInvoice INV-2231 for the Ridgeline pump, total 900\n",
                "b.pdf": "--- page 1 ---\nWarranty of the Ridgeline pump, order INV-2231\n"}
        for name in text:
            (self.root / name).write_bytes(b"%PDF fake " + name.encode())
        ui = Recorder()
        with mock.patch.object(ask.ask_docs, "extract", lambda full: text[os.path.basename(full)]):
            engine, agent = self.agent(["a bill for a pump"], ui)
            self.assertIn("INV-2231", agent.read_file("a.pdf"))
            agent.read_file("a.pdf")                            # learnt already: no model
            self.assertEqual(len(engine.prompts), 1)
            self.assertIn("a bill for a pump", (self.root / "a.summary.md").read_text(encoding="utf-8"))
            self.assertIn("Ridgeline", (self.root / "a.md").read_text(encoding="utf-8"))
            index = agent.index()
            index.add("b.pdf")
            related = index.related(index.find("total", 4))
            self.assertEqual([r[0] for r in related], ["b.pdf"])
            self.assertIn("2231", related[0][4])
            self.assertIn("Linked by", agent.knowledge_search("total"))
            index.scan(["a.pdf", "a.md", "a.summary.md", "b.pdf"], lambda m: None, lambda: False)
            self.assertEqual(index.parts_of("a.md"), [])        # our copies are not indexed

    def test_a_folder_is_read_when_opened_and_passages_go_with_the_question(self):
        (self.root / "pump.txt").write_text("The pressure limit of pump P-77 is 42 bar.\n", encoding="utf-8")
        ui = Recorder()
        engine, agent = self.agent(["42 bar"], ui)
        agent.prepare()
        self.assertTrue(ask.ask_index.exists(agent.root))
        agent.ask("what is the pressure limit?")
        self.assertIn("42 bar.", json.dumps(engine.prompts[0]))
        self.assertIn("[pump.txt, lines 1-1]", json.dumps(engine.prompts[0]))
        self.assertEqual(agent.passages("hello there"), "")
        with mock.patch.dict(os.environ, {"COLI_ASK_PASSAGES": "0"}):
            self.assertEqual(agent.passages("what is the pressure limit?"), "")

    def test_an_indexing_session_outlives_its_page(self):
        sys.path.insert(0, str(Path(ask.__file__).resolve().parents[1] / "ui"))
        import ask_bridge
        fake = self.root / "fake.py"
        fake.write_text("import sys\nfor line in sys.stdin:\n    pass\n", encoding="utf-8")
        (self.root / "sub").mkdir()
        bridge = ask_bridge.Bridge(str(fake), [str(self.root)], "http://127.0.0.1:1/v1")
        with mock.patch.object(ask_bridge.shutil, "which", lambda name: None):
            key = bridge.handle("new", {"sub": "sub"})[1]["id"]
            session = bridge.sessions[key]
            self.addCleanup(session.close)
            bridge.handle("send", {"id": key, "message": {"type": "user", "text": "/index"}})
            bridge.handle("close", {"id": key})
            self.assertEqual(bridge.handle("new", {"sub": "sub"})[1]["id"], key)
            other = bridge.handle("new", {"sub": "sub"})[1]["id"]
            self.assertNotEqual(other, key)
            self.addCleanup(bridge.sessions[other].close)
            session.add({"type": "done"})
            self.assertFalse(session.indexing())
            bridge.handle("close", {"id": key})
            self.assertNotIn(key, bridge.sessions)

    def test_research_recalls_file_summaries_then_parts(self):
        (self.root / "sub").mkdir()
        (self.root / "sub" / "robot.txt").write_text("Contact dynamics of the walking robot.\n", encoding="utf-8")
        ui = Recorder()
        engine, agent = self.agent(["a robot text", "answer [1]", "a broad answer"], ui)
        index = agent.index()
        index.add("sub/robot.txt")
        index.summarise(lambda s, t: "about a walking robot", lambda m: None, lambda: False)
        agent.research("contact dynamics")
        self.assertIn("about a walking robot", json.dumps(engine.prompts[0]))
        self.assertIn("Contact dynamics of", json.dumps(engine.prompts[0]))
        agent.research("zzzz qqqq")                      # no word matches: the summaries answer
        self.assertIn("sub/robot.txt: about a walking robot", json.dumps(engine.prompts[1]))

    def test_a_mode_gives_only_its_tools(self):
        (self.root / "COLIBRI.md").write_text("Test with make test.", encoding="utf-8")
        engine, agent = self.agent(["ok"], Recorder())
        everything = len(json.dumps(agent.tools())) + len(agent.system)
        agent.set_mode("html")
        agent.ask("hello")
        self.assertIn("create_document", engine.prompts[0])
        self.assertNotIn("run_command", engine.prompts[0])
        self.assertIn("Test with make test.", engine.prompts[0])
        self.assertLess(len(json.dumps(agent.tools())) + len(agent.system), everything * 0.7)
        self.assertIn("no tool", agent.use("run_command", json.dumps({"command": "ls"})))
        agent.set_mode("read")
        self.assertIn("no tool", agent.use("write_file", json.dumps({"path": "x", "content": "y"})))

    def test_search_looks_inside_documents_and_the_folder_template_is_used(self):
        import zipfile
        with zipfile.ZipFile(self.root / "d.docx", "w") as z:
            z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                       "<w:body><w:p><w:r><w:t>the invoice total is 12</w:t></w:r></w:p></w:body></w:document>")
        (self.root / "colibri-template.html").write_text("<title>{{title}}</title><main>{{content}}</main>", encoding="utf-8")
        engine, agent = self.agent([], Recorder())
        self.assertIn("d.docx:1: the invoice total is 12", agent.search("invoice"))
        agent.use("create_document", json.dumps({"path": "p.html", "content": "# Hi\ntext"}))
        self.assertEqual((self.root / "p.html").read_text(encoding="utf-8"),
                         "<title>Hi</title><main><h1>Hi</h1>\n<p>text</p></main>")

    def test_a_cut_off_tool_call_is_asked_for_in_pieces(self):
        ui = Recorder()
        engine, agent = self.agent(['[TOOL_CALLS]write_file[ARGS]{"path":"a.txt","content":"lon',
                                    call("write_file", path="a.txt", content="one\n"),
                                    call("write_file", path="a.txt", content="two\n", append=True), "Done."], ui)
        cut = iter([True, False, False, False])
        generate = engine.generate

        def limited(*args, **kwargs):
            result = generate(*args, **kwargs)
            result["length_limited"] = next(cut)
            return result

        engine.generate = limited
        agent.ask("write a.txt")
        self.assertEqual((self.root / "a.txt").read_text(encoding="utf-8"), "one\ntwo\n")
        self.assertIn("smaller pieces", engine.prompts[1])

    def test_a_large_context_does_not_keep_a_large_history(self):
        engine, agent = self.agent([], Recorder())
        agent.ctx = 100_000
        self.assertEqual(agent.budget(), ask.HISTORY_TOKENS * 3)

    def test_continuous_goes_on_until_finished_and_is_one_undo(self):
        ui = Recorder(answer=False)
        replies = [call("edit_file", path="app.py", old_text="helo", new_text="hello"), "I will now add a file.",
                   call("write_file", path="new.txt", content="x\n"), "All there.\nFINISHED"]
        engine, agent = self.agent(replies, ui)
        agent.continuous("fix the greeting and add new.txt")
        self.assertEqual((ui.asked, engine.replies, agent.auto), ([], [], False))
        agent.undo()
        self.assertFalse((self.root / "new.txt").exists())
        self.assertIn("helo", (self.root / "app.py").read_text(encoding="utf-8"))

    def test_continuous_stops_when_nothing_happens_or_rounds_run_out(self):
        ui = Recorder()
        engine, agent = self.agent(["I will."] * 3, ui)
        agent.continuous("do it")
        self.assertEqual(engine.replies, [])
        self.assertTrue(any("without changing" in n for n in ui.notes))
        engine.replies = [call("run_command", command="echo hi"), "more"] * 2
        agent.continuous("do it", rounds=2)
        self.assertTrue(any("after 2 rounds" in n for n in ui.notes))

    def test_each_file_gets_its_own_conversation(self):
        (self.root / "b.py").write_text("y = 1\n", encoding="utf-8")
        ui = Recorder()
        replies = [call("write_file", path="app.py", content="a = 1\n"), "ok", "no change"]
        engine, agent = self.agent(replies, ui)
        agent.history = [{"role": "user", "content": "earlier"}]
        agent.each("*.py", "tidy it")
        self.assertEqual(len(agent.history), 1)
        self.assertIn("return 'helo'", engine.prompts[0])
        self.assertNotIn("return 'helo'", engine.prompts[2])
        self.assertIn("y = 1", engine.prompts[2])
        self.assertTrue(any("2 of 2" in n for n in ui.notes))

    def test_html_is_built_from_markdown_without_raw_html(self):
        ui = Recorder()
        engine, agent = self.agent([], ui)
        agent.use("create_document", json.dumps({"path": "out/page.html", "content":
            "# Report <x>\n\n- **a** [bad](javascript:x) [ok](https://e.test)\n\n| h | i |\n|--|--|\n| 1 | <script> |"}))
        page = (self.root / "out/page.html").read_text(encoding="utf-8")
        self.assertIn("<h1>Report &lt;x&gt;</h1>", page)
        self.assertIn('<a href="https://e.test">ok</a>', page)
        self.assertNotIn("<script>", page)
        self.assertNotIn('href="javascript', page)
        self.assertEqual(ui.asked[0][0], "create")
        self.assertIn("Error", agent.use("edit_file", json.dumps({"path": "a.pdf", "old_text": "a", "new_text": "b"})))

    @unittest.skipUnless(importlib.util.find_spec("openpyxl") and importlib.util.find_spec("pptx"), "extra packages")
    def test_excel_and_powerpoint_are_created_read_and_undone(self):
        import openpyxl
        engine, agent = self.agent([], Recorder())
        agent.use("create_document", json.dumps({"path": "t.xlsx", "content":
            "## Costs\nitem | price\nbread | 2.5\nmilk | 1\ntotal | =SUM(B2:B3)\nbad | =HYPERLINK(\"x\")"}))
        sheet = openpyxl.load_workbook(self.root / "t.xlsx")["Costs"]
        self.assertEqual((sheet["B2"].value, sheet["B4"].value, sheet["B5"].data_type), (2.5, "=SUM(B2:B3)", "s"))
        self.assertIn("bread | 2.5", agent.use("read_file", json.dumps({"path": "t.xlsx"})))
        slides = "# Deck\n## One\n" + "".join(f"- p{i}\n" for i in range(9))
        agent.use("create_document", json.dumps({"path": "d.pptx", "content": slides}))
        text = agent.use("read_file", json.dumps({"path": "d.pptx"}))
        self.assertIn("slide 3", text)
        self.assertIn("p8", text)
        agent.undo()
        self.assertFalse((self.root / "d.pptx").exists())
        self.assertFalse((self.root / "t.xlsx").exists())

    @unittest.skipUnless(importlib.util.find_spec("pypdf"), "pypdf")
    def test_a_pdf_is_read_as_text(self):
        stream = b"BT /F1 12 Tf 20 100 Td (hello from pdf) Tj ET"
        objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
                   b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
                   b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream),
                   b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
        body, offsets = b"%PDF-1.4\n", []
        for number, item in enumerate(objects, 1):
            offsets.append(len(body))
            body += b"%d 0 obj%s endobj\n" % (number, item)
        table = b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
        (self.root / "a.pdf").write_bytes(body + table + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(body))
        ui = Recorder()
        engine, agent = self.agent(["ok"], ui)
        agent.ask("what does @a.pdf say?")
        self.assertIn("hello from pdf", engine.prompts[0])

    def test_auto_mode_refuses_windows_commands_too(self):
        for command in ("del app.py", "rmdir /s /q src", "cmd /c del x", "dir & del x", "move a b", "ren a b",
                        "Remove-Item x", "powershell -c ls", "type %USERPROFILE%\\x", "type \\Windows\\x"):
            self.assertNotEqual(ask.auto_refusal(command), "", command)
        for command in ("dir /b", "git log --format=%h", "python -m unittest", "grep -rn \"\\bfoo\" src"):
            self.assertEqual(ask.auto_refusal(command), "", command)

    def test_coli_passes_every_option_on(self):
        engine, url = self.serve(["ok"])
        coli = str(Path(__file__).parents[1] / "coli")
        session = str(self.root / "s.json")
        done = subprocess.run([sys.executable, coli, "chat", "--dir", str(self.root), "--url", url, "--web", "--auto",
                               "--no-suggest", "--max-steps", "5", "--temp", "0", "--session", session, "what is greet?"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("web_search", engine.prompts[0])
        self.assertIn("Auto mode", engine.prompts[0])
        self.assertNotIn("From the project graph", engine.prompts[0])
        self.assertTrue(os.path.exists(session))

    def test_json_mode(self):
        engine, url = self.serve([call("edit_file", path="app.py", old_text="helo", new_text="hello"), "Done."])
        process = subprocess.Popen(
            [sys.executable, str(HERE / "coli"), "chat", "--json", "--dir", str(self.root), "--url", url],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.kill)

        def send(**message):
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()

        def until(kind):
            seen = []
            for line in process.stdout:
                seen.append(json.loads(line))
                if seen[-1]["type"] == kind:
                    return seen
                if seen[-1]["type"] == "done":
                    break
            self.fail(f"no {kind} event: {seen}")

        self.assertEqual(until("ready")[-1]["files"], 1)
        send(type="user", text="fix")
        confirm = until("confirm")[-1]
        self.assertEqual(confirm["after"], "def greet():\n    return 'hello'\n")
        send(type="confirm", id=confirm["id"], ok=True)
        events = until("done")
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "delta"), "Done.")
        self.assertIn("hello", (self.root / "app.py").read_text(encoding="utf-8"))
        process.stdin.close()
        self.assertEqual(process.wait(timeout=20), 0)


if __name__ == "__main__":
    unittest.main()
