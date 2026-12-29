"""coli chat's figures in HTML pages."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import ask          # noqa: E402
import ask_docs     # noqa: E402
from ask_common import ToolError   # noqa: E402

try:
    import matplotlib   # noqa: F401
except ImportError:
    matplotlib = None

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


if __name__ == "__main__":
    unittest.main()
