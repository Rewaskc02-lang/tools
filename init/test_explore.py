"""Check local scanning, optional handoff boundaries and rejection of unsafe replies."""
from contextlib import chdir, redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import rattle_agent as agent
import rattle_explore as explore
import rattle_stack as stack


GAME = Path(__file__).resolve().parent / "examples/reward_game"
GOAL = "A chest pays once before reset."
SELECT = ["--file", "game.py", "--goal", GOAL]


class ExploreTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.root = Path("project")
        self.root.mkdir()
        shutil.copyfile(GAME / "game.py", self.root / "game.py")
        self.doc = json.loads((GAME / "proposal.json").read_bytes())
        self.replies = []
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        self.enterContext(patch("rattle_stack.read_index", side_effect=AssertionError))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError))

    def cli(self, *args, code=0):
        stream = io.StringIO()
        with redirect_stdout(stream), redirect_stderr(io.StringIO()):
            status = stack.main(["explore", str(self.root), *map(str, args), "--json"])
        self.assertEqual(status, code, stream.getvalue()[:800])
        return json.loads(stream.getvalue())

    def reply(self):
        path = Path("response.json")
        path.write_text(json.dumps(self.doc), encoding="utf-8")
        return path

    def test_offline_scan_never_executes_or_copies_code(self):
        for target in (".private", ".git", "node_modules", "dist", "vendor", "build"):
            directory = self.root / target
            directory.mkdir()
            (directory / "state.py").write_text("state = private")
        for name in ("api_keys.py", "clientSecrets.cs", "UserCredentials.ts", "authToken.py", ".env.js"):
            (self.root / name).write_text("state = private")
        (self.root / "hero.cs").write_text("void Tick() { playerState = HandleEvent(); hp--; }")
        (self.root / "actor.gd").write_text("func _input(event):\n    pass\n")
        (self.root / "machine.rt").write_text("pub fn step(state: u8) -> u8 { state }")
        (self.root / "panel.ts").write_text("throw Error('do not run'); const state = 2")
        result = self.cli("--out", "handoff")
        self.assertEqual(result["files_read"], 5)
        self.assertEqual(result["candidate_count"], 5)
        self.assertEqual(set(row["language"] for row in result["candidates"]),
                         {"C#", "GDScript", "Rattle", "TypeScript", "Python"})
        contents = [x.read_text(encoding="utf-8") for x in Path("handoff").iterdir()]
        self.assertNotIn("do not run", "".join(contents))
        self.assertNotIn("Mothlight Vault", "".join(contents))
        self.assertIn("one-based", "".join(contents))
        self.assertEqual(result["status"], "mapped")

    def test_binary_and_invalid_utf8_counts_against_budget(self):
        (self.root / "a.py").write_bytes(b"\x00" * 10)
        (self.root / "b.py").write_bytes(b"\xff" * 10)
        with patch.object(explore, "LIMIT_FILES", 2):
            report = self.cli()
        self.assertEqual(report["files_read"], 0)
        self.assertEqual(report["bytes_read"], 20)
        self.assertEqual(report["skipped"]["budget"], 1)

    def test_explicit_selection_cannot_escape_or_include_sensitive_names(self):
        for path in ("../game.py", "/game.py", r"sub\game.py", "node_modules/x.js", ".git/info.js",
                     "game.py/../game.py", "credentials.py", "not-present.kt"):
            with self.subTest(name=path):
                self.cli("--file", path, code=2)
        self.cli(*SELECT, "--file", "game.py", code=2)

    @unittest.skipUnless(os.name == "posix", "POSIX link handling")
    def test_symlinks_and_hardlinks_are_skipped(self):
        Path("other.py").write_text("state = private")
        (self.root / "link.py").symlink_to(Path("../other.py"))
        (self.root / "hard.py").hardlink_to("other.py")
        (self.root / "linked").symlink_to(Path(".."), target_is_directory=True)
        self.assertEqual(self.cli()["files_read"], 1)
        for name in ("link.py", "hard.py", "linked/other.py"):
            self.cli("--file", name, code=2)

    def test_safe_offline_import_and_source_binding(self):
        self.cli(*SELECT, "--out", "one")
        opts = [*SELECT, "--proposal", self.reply(), "--from-map", "one/map.json"]
        result = self.cli(*opts, "--out", "two")
        self.assertEqual(result["source_check"], "map_matched")
        self.assertEqual(json.loads(Path("two/proposal.json").read_bytes()), self.doc)
        self.assertEqual(json.loads(Path("two/machine.json").read_bytes()),
                         json.loads((GAME / "machine.json").read_bytes()))
        self.assertTrue(Path("two/rattle/src/lib.rt").is_file())
        self.cli(*opts, "--out", "two", code=2)
        (self.root / "game.py").write_text("pass\n" * 90)
        self.assertIn("source changed", self.cli(*opts, "--out", "three", code=2)["error"])
        self.assertFalse(Path("three").exists())

    def test_malformed_evidence_does_not_create_a_project(self):
        record = self.doc["evidence"][0]
        for update in ({"file": "../game.py"}, {"rule": "other"}, {"line": 10000}, {"line": True},
                       {"reason": "\x1b[2J"}):
            self.doc["evidence"][0] = {**record, **update}
            self.cli(*SELECT, "--proposal", self.reply(), "--out", "bad", code=2)
            self.assertFalse(Path("bad").exists())

    def test_agents_can_abstain(self):
        self.doc.update(machine=None, evidence=[], assumptions=["Missing hidden game state."])
        result = self.cli(*SELECT, "--proposal", self.reply(), "--out", "uncertain", code=1)
        self.assertEqual(result["status"], "unmodeled")
        self.assertFalse(Path("uncertain/rattle").exists())

    def test_counterexample_is_retained_without_emitting_proof_project(self):
        item = next(row for row in self.doc["machine"]["transitions"]
                    if row["from"] == "claimed" and row["event"] == "claim")
        item["effect"] = "coin"
        result = self.cli(*SELECT, "--proposal", self.reply(), "--out", "contradiction", code=1)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["model"]["violations"][0]["replay"], ["left", "right", "claim", "claim"])
        self.assertTrue(Path("contradiction/findings.json").exists())
        self.assertFalse(Path("contradiction/rattle").exists())

    def test_agent_requires_explicit_goal_file_and_fresh_destination(self):
        with patch.object(agent, "draft", side_effect=AssertionError):
            self.cli("--agent", "codex", "--goal", GOAL, "--out", "draft", code=2)
            self.cli("--agent", "codex", "--file", "game.py", "--out", "draft", code=2)
            self.cli("--agent", "codex", *SELECT, code=2)
            self.cli("--agent", "codex", *SELECT, "--out", "project", code=2)
            self.assertFalse(Path("draft").exists())

    def test_mock_provider_receives_only_selected_file_in_a_read_only_session(self):
        (self.root / "unselected.py").write_text("state = 'Do not send me'")
        def fake(command, **kwargs):
            self.assertFalse(kwargs["shell"])
            self.assertEqual(command[command.index("--sandbox") + 1], "read-only")
            self.assertEqual(command[-1], "-")
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            self.assertNotIn(str(self.root.resolve()), kwargs["env"]["PATH"])
            self.assertNotIn(b"Do not send me", kwargs["input"])
            self.assertIn(b"game.py", kwargs["input"])
            self.assertIn(b"Mothlight Vault", kwargs["input"])
            self.assertNotIn("game.py", " ".join(command))
            self.assertFalse(kwargs["cwd"].is_relative_to(self.root.resolve()))
            self.assertEqual(json.loads((kwargs["cwd"] / "reply.schema.json").read_bytes()), agent.reply_schema())
            kwargs["stdout"].write(json.dumps(self.doc).encode())
            return subprocess.CompletedProcess(command, 0)
        with (patch.dict(os.environ, {"OPENAI_API_KEY": "not-used",
                                      "PATH": str(self.root.resolve()) + os.pathsep + os.environ["PATH"]}),
              patch("shutil.which", return_value=sys.executable),
              patch("subprocess.run", side_effect=fake) as call):
            result = self.cli("--agent", "codex", *SELECT, "--out", "review")
            call.assert_called_once()
        self.assertEqual(result["status"], "needs_review")

    def test_mock_provider_invalid_reply_never_writes_a_project(self):
        for response in (b"{}", b"[]", b'{"a":1,"a":2}', b"malformed", b"a"*1048577):
            def fake(command, **kwargs):
                kwargs["stdout"].write(response)
                return subprocess.CompletedProcess(command, 0)
            with (patch("shutil.which", return_value=sys.executable),
                  patch("subprocess.run", side_effect=fake)):
                self.cli("--agent", "codex", *SELECT, "--out", "review", code=2)
                self.assertFalse(Path("review").exists())

    def test_substituted_program_and_likely_private_material_are_blocked(self):
        with patch("shutil.which", return_value=str(self.root / "game.py")):
            self.cli("--agent", "codex", *SELECT, "--out", "review", code=2)
        (self.root / "game.py").write_text("password = 'fixture-value'")
        with patch("shutil.which", return_value=sys.executable):
            self.assertIn("private material", self.cli("--agent", "codex", *SELECT, "--out", "review", code=2)["error"])

    def test_demo_file_limit_is_enforced_before_provider_lookup(self):
        (self.root / "game.py").write_bytes(b"A" * (explore.SEND_LIMIT + 1))
        with patch("shutil.which", side_effect=AssertionError):
            self.cli("--agent", "codex", *SELECT, "--out", "review", code=2)


if __name__ == "__main__":
    unittest.main()
