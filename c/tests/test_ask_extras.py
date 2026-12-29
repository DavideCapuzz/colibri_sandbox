"""coli chat's auto mode."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
import ask          # noqa: E402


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
