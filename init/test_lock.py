"""Offline lock reproducibility, integrity, and migration of generated clients."""

import contextlib
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import rattle_add as add
import rattle_check as check
import rattle_init as init
import rattle_lock as lock
import rattle_pack as pack
from test_core import EXPECTED_USES, all_selections, cli_selections, expected_closure


SAMPLE = Path(__file__).resolve().parent / "examples/sample_data/rattle-package.json"
ARCHIVE = "sample_data-1.0.0.zip"
URL = "https://example.org/releases/v1.0.0/" + ARCHIVE


class LockTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.chdir(self.root))
        for api in ("subprocess.Popen", "socket.socket.connect", "urllib.request.urlopen"):
            self.enterContext(patch(api, side_effect=AssertionError(api)))

    def cli(self, command, *args, fail=False):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            try:
                result = command.main(list(args))
            except SystemExit as error:
                result = error.code
        self.assertEqual(2 if fail else 0, result, err.getvalue() or out.getvalue())
        return out.getvalue()

    def test_every_selection_locks_exactly_the_reachable_targets(self):
        for names in all_selections():
            with self.subTest(names=names):
                record = json.loads(init._lock_text("client", names))
                self.assertEqual(record["direct"], list(names))
                if not names:
                    self.assertIsNone(record["package"])
                    continue
                package = lock.LockedPackage.parse(record["package"], record["direct"])
                expected = expected_closure(names)
                self.assertEqual(package.report(False)["closure"], expected)
                graph = record["package"]["libraries"]
                self.assertEqual({key: row["uses"] for key, row in graph.items()},
                                 {key: EXPECTED_USES[key] for key in expected})

    def test_incremental_add_matches_direct_selection(self):
        for number, names in enumerate(cli_selections()):
            with self.subTest(names=names):
                args = [s for name in reversed(names) for s in ("--with", name)]
                receiver = f"test_{number}"
                self.cli(init, receiver, *args)
                report = lock.check_project(Path(receiver))
                self.assertEqual(report["direct"], list(names))
                self.assertEqual(report["closure"], expected_closure(names))
                original = (Path(receiver) / "rattle.lock").read_bytes()
                self.assertNotIn(str(self.root).encode(), original)
                other = Path("incremental_" + receiver)
                other.mkdir()
                with contextlib.chdir(other):
                    self.cli(init, receiver)
                    for name in names:
                        self.cli(add, "--project", receiver, name)
                    self.assertEqual(original, (Path(receiver) / "rattle.lock").read_bytes())

    def test_pins_remain_valid_if_bundled_version_changes(self):
        self.cli(init, "app", "--with", "linear")
        original_version = init.CORE_VERSION
        with patch.object(init, "CORE_VERSION", "9.9.9"), patch.object(init, "CORE_SHA256", "0" * 64):
            self.assertEqual(lock.check_project(Path("app"))["version"], original_version)
            self.cli(add, "--project", "app", "binary", fail=True)

    def test_user_source_edits_are_not_dependency_drift(self):
        self.cli(init, "app", "--with", "binary")
        with contextlib.chdir("app"):
            Path("src/lib.rt").write_text("// work in progress\n")
            for name in ("MODULE.bazel", "BUILD.bazel", "rattle.lock"):
                path = Path(name)
                path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
            self.assertIn("bytes", self.cli(lock))
            self.cli(check, "--dry-run")
            error = json.loads(self.cli(check, "--locked", "--dry-run", "--json", fail=True))
            self.assertIn("MODULE.bazel.lock", error["error"])
            Path("MODULE.bazel.lock").write_text("{}")
            preview = json.loads(self.cli(check, "--locked", "--dry-run", "--json"))
            self.assertIn("--lockfile_mode=error", preview["command"])
            self.assertEqual(Path("MODULE.bazel.lock").read_text(), "{}")

    def test_drift_does_not_repair_or_start_bazel(self):
        for i, name in enumerate(("MODULE.bazel", "BUILD.bazel", "rattle.lock")):
            self.cli(init, f"app{i}", "--with", "bytes")
            with contextlib.chdir(f"app{i}"):
                path = Path(name)
                text = path.read_text()
                if name == "BUILD.bazel":
                    text = text.replace("//bytes:", "//spans:")
                else:
                    text = text.replace(init.CORE_SHA256, "0"*64)
                path.write_text(text)
                report = json.loads(self.cli(lock, "--check", "--json", fail=True))
                self.assertEqual(report["status"], "error")
                build = json.loads(self.cli(check, "--dry-run", "--json", fail=True))
                self.assertEqual(build["status"], "setup_error")
                self.assertIsNone(build["bazel_exit_code"])
                self.cli(add, "math", fail=True)
                self.assertEqual(path.read_text(), text)

    def test_malformed_locks_and_unknown_references(self):
        self.cli(init, "app", "--with", "binary")
        with contextlib.chdir("app"):
            path = Path("rattle.lock")
            doc = json.loads(path.read_text())
            for change in ({"schema": "other"}, {"project": []}, {"direct": ["missing"]},
                           {"direct": [1]}, {"direct": ["binary"] * 2}, {"package": None},
                           {"extra": True}):
                path.write_text(json.dumps({**doc, **change}))
                self.cli(lock, "--check", fail=True)
            doc["package"]["libraries"]["binary"]["uses"] = []
            path.write_text(json.dumps(doc))
            self.cli(lock, "--check", fail=True)

    def test_legacy_generated_core_build_gains_lock_without_replacing_source(self):
        # Create exactly the two old generated files and custom source.
        Path("MODULE.bazel").write_text(init._module("legacy", False))
        Path("BUILD.bazel").write_text(init._build("legacy", ()))
        Path("custom.rt").write_text("local")
        self.cli(lock, fail=True)
        self.assertIn("rattle.lock", self.cli(add, "math", "--dry-run"))
        self.assertFalse(Path("rattle.lock").exists())
        self.cli(add, "math")
        self.assertEqual(lock.check_project(Path("."))["direct"], ["math"])
        self.assertEqual(Path("custom.rt").read_text(), "local")

    def test_core_lock_cannot_hide_or_redirect_the_transitive_library(self):
        self.cli(init, "client", "--with", "binary")
        path = Path("client/rattle.lock")
        text = path.read_text()
        for mode in ("hide", "redirect"):
            doc = json.loads(text)
            libs = doc["package"]["libraries"]
            if mode == "hide":
                libs["binary"]["uses"] = []
                libs.pop("bytes")
            else:
                libs["bytes"]["label"] = "@rattlestack_core//elsewhere:stack_bytes"
            path.write_text(json.dumps(doc))
            self.cli(lock, "--project", "client", "--check", fail=True)

    def test_first_lock_is_never_truncated_and_preserves_a_racing_writer(self):
        path = Path("rattle.lock")
        with patch("os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                add._update(path, None, "complete")
        self.assertFalse(path.exists())
        path.write_text("other writer")
        with self.assertRaises(FileExistsError):
            add._update(path, None, "complete")
        self.assertEqual(path.read_text(), "other writer")

    def test_failed_final_write_is_recoverable_by_repeating_the_same_add(self):
        self.cli(init, "numbers", "--with", "bytes")
        real = add._update

        def interrupt(path, old, new):
            if path.name == "rattle.lock":
                raise OSError("interrupted")
            real(path, old, new)

        with contextlib.chdir("numbers"):
            with patch.object(add, "_update", side_effect=interrupt):
                self.cli(add, "linear", fail=True)
            self.cli(lock, fail=True)
            self.cli(add, "math", fail=True)
            self.cli(add, "linear")
            self.assertEqual(lock.check_project(Path("."))["closure"], ["bytes","linear","math"])

    def test_fresh_machine_can_verify_the_vendored_project(self):
        self.cli(pack, str(SAMPLE), "--out", "author")
        self.cli(init, "client", "--catalog", "author/catalog.json", "--with", "text")
        self.cli(lock, "--project", "client", "--catalog", "author/catalog.json", "--check")
        shutil.copytree("client", "moved")
        Path("author").rename("archived-fixture")
        with contextlib.chdir("moved"):
            for name in ("rattle.lock", "MODULE.bazel", "BUILD.bazel", "README.md"):
                self.assertNotIn(str(self.root), Path(name).read_text())
            report = json.loads(self.cli(lock, "--json"))
            self.assertEqual(report["vendored_files"], 9)
            self.assertEqual(report["direct"], ["text"])
            self.assertIn("local_path_override", Path("MODULE.bazel").read_text())
            self.assertEqual(Path(".gitignore").read_text(), "/bazel-*\n")
            self.cli(check, "--dry-run")
            Path("vendor/sample_data-1.0.0/codec/wire/src/lib.rt").write_text("edited")
            self.cli(lock, "--check", fail=True)
            self.cli(check, "--json", "--dry-run", fail=True)

    def test_local_lock_digest_is_bound_to_the_generated_module(self):
        self.cli(pack, str(SAMPLE), "--out", "local")
        self.cli(init, "app", "--catalog", "local/catalog.json", "--with", "wire")
        path = Path("app/rattle.lock")
        record = json.loads(path.read_text())
        record["package"]["sha256"] = "2" * 64
        path.write_text(json.dumps(record))
        self.cli(lock, "--project", "app", "--check", fail=True)

    def test_same_version_changed_pin_fails_an_explicit_refresh_check(self):
        self.cli(pack, str(SAMPLE), "--out", "remote", "--url", URL)
        catalog = Path("remote/catalog.json")
        self.cli(init, "client", "--catalog", str(catalog), "--with", "wire")
        project = Path("client")
        self.assertFalse((project/"vendor").exists())
        locked = (project/"rattle.lock").read_bytes()
        self.assertTrue(lock.check_project(project, catalog)["catalog_compared"])
        data = json.loads(catalog.read_text())
        data["sha256"] = "1"*64
        catalog.write_text(json.dumps(data))
        self.cli(lock, "--project", "client", "--catalog", str(catalog), fail=True)
        self.assertEqual((project/"rattle.lock").read_bytes(), locked)
        self.cli(lock, "--project", "client", "--check")


if __name__ == "__main__":
    unittest.main()
