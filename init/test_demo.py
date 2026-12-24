from contextlib import chdir, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import rattle_demo as demo
import rattle_stack as stack


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        for operation in ("subprocess.Popen", "socket.socket.connect", "rattle_stack.read_index"):
            self.enterContext(patch(operation, side_effect=AssertionError(operation)))

    def cli(self, *args, status=0):
        with redirect_stdout(io.StringIO()) as result:
            self.assertEqual(stack.main(["demo", *args, "--json"]), status)
        return json.loads(result.getvalue())

    def test_builtin_shows_first_mismatch_in_recordings_with_no_writes(self):
        report = self.cli()
        self.assertEqual(report["status"], "reproduced")
        self.assertEqual(report["witness"], ["left", "right", "claim", "claim"])
        self.assertEqual(report["checks"]["fixed"]["checked_pairs"], 16)
        self.assertEqual(report["checks"]["broken"]["status"], "failed")
        self.assertEqual([r["wallet"] for r in report["replay"]["broken"]], [0, 0, 1, 2])
        self.assertEqual([r["wallet"] for r in report["replay"]["fixed"]], [0, 0, 1, 1])
        self.assertEqual(list(Path(".").iterdir()), [])

    def test_copies_only_the_reviewed_files_and_preserves_edits(self):
        self.cli("--out", "vault")
        self.assertEqual(sorted(x.name for x in Path("vault").iterdir()), sorted(demo.FILES))
        for path in Path("vault").iterdir():
            self.assertEqual(path.read_text(encoding="utf-8"), (demo.DATA / path.name).read_text(encoding="utf-8"))
        code = Path("vault/game.py")
        code.write_text("# user edits\n")
        self.cli("--out", "vault", status=2)
        self.assertEqual(code.read_text(), "# user edits\n")
        self.cli("--out", "other", "--out", "next", status=2)
        self.assertFalse(Path("other").exists())

    def test_the_demo_refuses_a_false_success(self):
        self.cli("--out", "example")
        folder = Path("example").resolve()
        (folder / "broken.json").write_bytes((folder / "fixed.json").read_bytes())
        with patch.object(demo, "DATA", folder):
            self.cli("--out", "bad", status=2)
        self.assertFalse(Path("bad").exists())


if __name__ == "__main__":
    unittest.main()
