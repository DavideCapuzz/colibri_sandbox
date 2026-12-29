import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import coli_docs      # noqa: E402
import ask_index      # noqa: E402


class ColiDocs(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "p"
        self.root.mkdir()
        patch = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(Path(self.temp.name) / "cache"),
                                             "LOCALAPPDATA": str(Path(self.temp.name) / "cache")})
        patch.start()
        self.addCleanup(patch.stop)

    def test_outline_of_code_and_pages(self):
        python = "import os\n\n@cached\ndef load():\n    pass\n\nclass Pump:\n    def start(self):\n        pass\n"
        self.assertEqual(ask_index.outline("a.py", python), [(3, "load"), (7, "Pump"), (8, "Pump.start")])
        code = "static int read_pump(int id)\n{\n    if (id) return open(id);\n}\nint decl(void);\nstruct pump {\n};\n"
        self.assertEqual([n for _, n in ask_index.outline("a.c", code)], ["read_pump", "pump"])
        self.assertEqual(ask_index.outline("a.css", ".card h1 {\n  color: red;\n}\n"), [(1, ".card h1")])

    def test_a_part_is_cut_at_a_function_and_named(self):
        text = "".join(f"def f{i}():\n" + "    x = 1\n" * 150 + "\n" for i in range(4))
        parts = ask_index.split(text, False, ask_index.outline("a.py", text))
        self.assertTrue(all(body.startswith("def f") for _, body in parts))
        self.assertIn("(f0)", parts[0][0])

    def test_context_finds_the_passage_and_stays_in_budget(self):
        (self.root / "pump.c").write_text("int pressure_limit(void)\n{\n    return 42;\n}\n", encoding="utf-8")
        (self.root / "page.html").write_text("<style>p{}</style><h1>Garden</h1><p>soil</p>", encoding="utf-8")
        text, used = coli_docs.context(str(self.root), "what is the pressure_limit?", 800)
        self.assertIn("return 42", text)
        self.assertLessEqual(len(text), 2400)
        self.assertEqual(used[0][0], "pump.c")
        self.assertEqual(coli_docs.read(str(self.root / "page.html")), "# Garden\nsoil")

    def test_convert_keeps_an_existing_file(self):
        source, target = self.root / "a.c", self.root / "a.md"
        source.write_text("int x;\n", encoding="utf-8")
        coli_docs.convert(str(source), str(target))
        self.assertIn("```c\nint x;", target.read_text(encoding="utf-8"))
        with self.assertRaises(coli_docs.ToolError):
            coli_docs.convert(str(source), str(target))


if __name__ == "__main__":
    unittest.main()
