"""Exercise rattle-check without launching Bazel or changing a checkout."""

import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import rattle_check
from rattle_init import _build_args


GOALS = Path(__file__).resolve().parents[1] / "goals"


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.home = str(Path.cwd() / "with spaces")
        self.module = Path(self.home) / "rattle"
        self.files = {
            Path("MODULE.bazel"): 'module(name = "demo")\n\nbazel_dep(name = "rattle")\n',
            Path("BUILD.bazel"): '''load("@rattle//bazel:rules.bzl", "rattle_library")

rattle_library(
    name = "demo",
    visibility = ["//visibility:public"],
)
''',
            self.module / "MODULE.bazel": "",
            self.module / "build/rattle": "",
        }
        self.enterContext(patch.dict(os.environ, {"RATTLE_HOME": self.home}, clear=True))
        self.enterContext(patch.object(Path, "is_file", autospec=True, side_effect=self.files.__contains__))
        self.enterContext(patch.object(Path, "read_text", autospec=True,
                                       side_effect=lambda path, **kw: self.files[path]))
        # Isolate both lock files from whichever checkout runs the tests.
        self.locks = {}
        self.enterContext(patch.object(Path, "lstat", autospec=True, side_effect=self.lock_stat))
        self.check_project = Mock()
        self.hashes = self.enterContext(patch.object(rattle_check, "_lock_hashes",
                                                     return_value={"rattle.lock": b"a", "MODULE.bazel.lock": b"b"}))
        self.enterContext(patch.dict(sys.modules, {
            "rattle_goals": None,
            "rattle_lock": SimpleNamespace(check_project=self.check_project),
        }))
        self.access = self.enterContext(patch("os.access", return_value=True))
        self.which = self.enterContext(patch("shutil.which", return_value="/tools/bazel"))
        self.bazel = self.enterContext(patch("subprocess.Popen"))
        self.proc = self.bazel.return_value.__enter__.return_value

    def lock_stat(self, path):
        if path not in self.locks:
            raise FileNotFoundError(str(path))
        return self.locks[path]

    def invoke(self, *args, log=b"", code=0, expect=None):
        self.proc.stdout = io.BytesIO(log)
        self.proc.wait.return_value = code
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = rattle_check.main(list(args))
        self.assertEqual(result, code if expect is None else expect, err.getvalue())
        if "--json" in args:
            report = json.loads(out.getvalue())
            self.assertEqual(report["schema"], "rattle-check/1")
            self.assertEqual(report["exit_code"], result)
            return report, err.getvalue()
        return out.getvalue(), err.getvalue()

    def with_goals(self):
        # Only the integration tests need the adjacent checkout's reader.
        if not GOALS.is_dir():
            self.skipTest("No adjacent goals checkout")
        self.enterContext(patch.object(sys, "path", [str(GOALS), *sys.path]))
        sys.modules.pop("rattle_goals")
        return b"\n".join((GOALS / "fixtures" / name).read_bytes()
                          for name in ("distance.log", "earliest.log"))

    def test_generated_target_and_bazel_arguments(self):
        report, err = self.invoke("--json", log=b"INFO: Build completed\n")
        self.assertEqual(err, "INFO: Build completed\n")
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["bazel_exit_code"], 0)
        self.assertEqual(report["target"], "//:demo")
        self.assertIsNone(report["parser"])
        command = ["bazel", *_build_args("demo", str(self.module))]
        self.assertEqual(report["command"], command)
        self.bazel.assert_called_once_with(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.check_project.assert_not_called()

    def test_locked_checks_project_before_bazel_lock_and_tools(self):
        for error in (FileNotFoundError("missing rattle.lock"), ValueError("stale rattle.lock")):
            self.check_project.side_effect = error
            for options in ([], ["--dry-run"]):
                with self.subTest(error=error, options=options):
                    report, err = self.invoke("--locked", "--json", *options, expect=2)
                    self.assertEqual(err, "")
                    self.assertEqual(report["status"], "setup_error")
                    self.assertEqual(report["error"], str(error))
                    self.assertIsNone(report["bazel_exit_code"])
                    self.check_project.assert_called_with(Path("."))
        self.which.assert_not_called()
        self.bazel.assert_not_called()

    def test_incomplete_install_only_blocks_projects_requiring_validation(self):
        with patch.dict(sys.modules, {"rattle_lock": None}):
            report, _ = self.invoke("--locked", "--json", expect=2)
            self.assertEqual(report["status"], "setup_error")
            self.assertIn("rattle.lock", report["error"])
            self.bazel.assert_not_called()
            preview, _ = self.invoke("--dry-run", "--json")
            self.assertEqual(preview["status"], "dry_run")

    def test_locked_requires_existing_unlinked_regular_bazel_lock(self):
        self.locks[Path("rattle.lock")] = SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=1)
        for mode, links in ((None, 0), (stat.S_IFLNK, 1), (stat.S_IFDIR, 1), (stat.S_IFREG, 2)):
            if mode is not None:
                self.locks[Path("MODULE.bazel.lock")] = SimpleNamespace(st_mode=mode, st_nlink=links)
            for options in ([], ["--dry-run"]):
                with self.subTest(mode=mode, links=links, options=options):
                    report, _ = self.invoke("--locked", "--json", *options, expect=2)
                    self.assertEqual(report["status"], "setup_error")
                    self.assertIn("MODULE.bazel.lock", report["error"])
                    self.assertIsNone(report["bazel_exit_code"])
        self.which.assert_not_called()
        self.bazel.assert_not_called()

    def test_locked_preview_matches_build_and_preserves_bazel_failure(self):
        for name in ("rattle.lock", "MODULE.bazel.lock"):
            self.locks[Path(name)] = SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=1)
        options = ["--locked", "--target", "//wire:consumer", "--json"]
        plan, _ = self.invoke(*options, "--dry-run")
        self.assertEqual(plan["status"], "dry_run")
        self.assertEqual(plan["command"][-2:], ["--lockfile_mode=error", "//wire:consumer"])
        self.check_project.assert_called_once_with(Path("."))
        self.which.assert_not_called()
        self.bazel.assert_not_called()

        log = b"ERROR: Bazel dependency lock is out of date\n"
        report, err = self.invoke(*options, log=log, code=48)
        self.assertEqual(self.check_project.call_count, 2)
        self.assertEqual(report["command"], plan["command"])
        self.bazel.assert_called_once_with(plan["command"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["bazel_exit_code"], 48)
        self.assertEqual(err, log.decode())

    def test_locked_build_that_changes_a_lock_cannot_report_success(self):
        for name in ("rattle.lock", "MODULE.bazel.lock"):
            self.locks[Path(name)] = SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=1)
        for name in ("rattle.lock", "MODULE.bazel.lock"):
            self.hashes.side_effect = [{name: b"original"}, {name: b"changed"}]
            report, _ = self.invoke("--json", "--locked", expect=2)
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["bazel_exit_code"], 0)
            self.assertIn(name, report["error"])
        self.hashes.side_effect = [{"rattle.lock": b"original"}, FileNotFoundError("missing lock")]
        report, _ = self.invoke("--json", "--locked", code=47)
        self.assertEqual(report["bazel_exit_code"], 47)
        self.assertIn("missing lock", report["error"])

    def test_first_build_checks_project_without_forcing_bazel_lock(self):
        self.locks[Path("rattle.lock")] = SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=1)
        report, _ = self.invoke("--json")
        self.check_project.assert_called_once_with(Path("."))
        self.assertEqual(report["command"], ["bazel", *_build_args("demo", str(self.module))])

    def test_ordinary_build_cannot_bypass_changed_vendor_or_dangling_lock(self):
        for mode, error in ((stat.S_IFREG, "vendored file changed"), (stat.S_IFLNK, "linked rattle.lock")):
            with self.subTest(error=error):
                self.locks[Path("rattle.lock")] = SimpleNamespace(st_mode=mode, st_nlink=1)
                self.check_project.side_effect = ValueError(error)
                report, _ = self.invoke("--json", expect=2)
                self.assertEqual(report["status"], "setup_error")
                self.assertEqual(report["error"], error)
                self.assertIsNone(report["bazel_exit_code"])
        self.bazel.assert_not_called()

    def test_dry_run_accepts_generated_library_with_core_dependencies(self):
        self.files[Path("MODULE.bazel")] += 'bazel_dep(name = "rattlestack_core")\n'
        build = Path("BUILD.bazel")
        self.files[build] = self.files[build].replace("\n)\n", '''
    deps = [
        "@rattlestack_core//bytes:stack_bytes",
        "@rattlestack_core//spans:stack_spans",
    ],
)
''')
        os.environ.clear()
        report, err = self.invoke("--dry-run", "--json")
        self.assertEqual(err, "")
        self.assertEqual(report["status"], "dry_run")
        self.assertIsNone(report["bazel_exit_code"])
        self.assertIn("--override_module=rattle=$RATTLE_HOME/rattle", report["command"])
        self.assertEqual(report["command"][-1], "//:demo")
        out, _ = self.invoke("--dry-run")
        self.assertEqual(shlex.split(out.replace("$RATTLE_HOME", self.home)),
                         ["bazel", *_build_args("demo", str(self.module))])
        self.bazel.assert_not_called()
        self.which.assert_not_called()
        self.access.assert_not_called()

    def test_explicit_label_needs_only_a_root_module(self):
        self.files.pop(Path("BUILD.bazel"))
        self.files[Path("MODULE.bazel")] = 'module(name = get_name())\n'
        for label in ("//:another", "//examples/nested-v2:consumer.test"):
            report, _ = self.invoke("--target", label, "--json")
            self.assertEqual(report["command"][-1], label)
            self.assertEqual(report["target"], label)
        self.files.pop(Path("MODULE.bazel"))
        self.assertIn("MODULE.bazel", self.invoke("--target", "//:demo", expect=2)[1])

    def test_refuses_ambiguous_or_dynamic_build_files(self):
        build = Path("BUILD.bazel")
        original = self.files[build]
        for text in (original + 'rattle_library(name = "another")\n',
                     original.replace('"demo"', '"unrelated"'),
                     original.replace('"demo"', 'compute_name()'), ""):
            self.files[build] = text
            self.assertIn("--target", self.invoke(expect=2)[1])
        self.files[build] = original
        self.files[Path("MODULE.bazel")] = '# module(name = "demo")\n'
        self.assertIn("--target", self.invoke(expect=2)[1])
        self.bazel.assert_not_called()

    def test_bad_options_and_wildcards_return_structured_errors(self):
        cases = [["--target", label] for label in (
            "//...", "//...:demo", "//foo/...:demo", "//pkg:*", "//:all", "//p:all-targets",
            "//p", "//:demo --jobs=1", "//p:demo\n", "@other//:demo", "//../foo:demo",
            "//p//q:demo", "//p:x;y", "//p:", "//:", ":demo", "--keep_going",
        )]
        cases.extend([["--dry"], ["--target"], ["--target", "//:a", "--target", "//:b"]])
        for args in cases:
            with self.subTest(args=args):
                report, err = self.invoke("--json", *args, expect=2)
                self.assertEqual(err, "")
                self.assertEqual(report["status"], "setup_error")
                self.assertIsNone(report["bazel_exit_code"])
                self.assertTrue(report["error"])
        self.bazel.assert_not_called()

    def test_missing_or_incomplete_toolchain(self):
        for home in ("", "relative", self.home + "-other"):
            os.environ["RATTLE_HOME"] = home
            self.assertIn("RATTLE_HOME", self.invoke(expect=2)[1])
        os.environ["RATTLE_HOME"] = self.home
        self.access.return_value = False
        self.assertIn("executable", self.invoke(expect=2)[1])
        self.access.return_value = True
        self.which.return_value = None
        self.assertIn("PATH", self.invoke(expect=2)[1])
        self.bazel.assert_not_called()
        self.which.return_value = "/tools/bazel"
        self.bazel.side_effect = PermissionError("Permission denied")
        report, _ = self.invoke("--json", expect=2)
        self.assertIn("Permission denied", report["error"])
        self.assertIsNone(report["bazel_exit_code"])

    def test_raw_failure_without_reader(self):
        raw = b"ERROR: package does not exist\n"
        report, err = self.invoke("--json", code=7, log=raw)
        self.assertEqual(err, raw.decode())
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["bazel_exit_code"], 7)
        self.assertIsNone(report["parser"])
        self.assertEqual(report["goals"], [])
        out, _ = self.invoke(log=raw, code=7)
        self.assertIn("rattle-goals", out)

    def test_both_fixture_formats_and_raw_log(self):
        raw = self.with_goals()
        report, err = self.invoke("--json", log=raw, code=1)
        self.assertEqual(err, raw.decode())
        self.assertEqual(report["parser"], "rattle-goals")
        goal, = report["goals"]
        self.assertEqual(goal["name"], "returns-clause-case2")
        self.assertEqual(goal["reported_arguments"], {"a": "1", "b": "0"})
        proof, = report["proof_errors"]
        self.assertEqual(proof["path"], "broken/proofs/Lib.antt")
        self.assertTrue(proof["expected"] and proof["found"])
        out, _ = self.invoke(log=raw, code=1)
        self.assertIn("returns-clause-case2", out)
        self.assertIn("broken/proofs/Lib.antt:10:24", out)

    def test_build_verdict_does_not_depend_on_diagnostics(self):
        raw = self.with_goals()
        report, _ = self.invoke("--json", log=raw)
        self.assertEqual(report["status"], "passed")
        self.assertTrue(report["goals"])
        out, _ = self.invoke(log=b"ERROR: unknown failure\n", code=36)
        self.assertIn("No recognized proof diagnostics", out)
        with patch("rattle_goals.parse", side_effect=RuntimeError("bad reader")):
            report, err = self.invoke("--json", log=raw, code=36)
            self.assertEqual(err, raw.decode())
            self.assertIn("bad reader", report["diagnostic_error"])
            self.assertEqual(report["bazel_exit_code"], 36)

    def test_ascii_console_and_non_utf8_log_preserve_exit_and_bytes(self):
        log = self.with_goals() + b"\n\xfe"
        self.proc.wait.return_value = 39
        for args in ([], ["--json"]):
            with self.subTest(args=args):
                self.proc.stdout = io.BytesIO(log)
                out = io.TextIOWrapper(io.BytesIO(), encoding="ascii", write_through=True)
                err = io.TextIOWrapper(io.BytesIO(), encoding="ascii", write_through=True)
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(rattle_check.main(args), 39)
                self.assertEqual(err.buffer.getvalue(), log)
                text = out.buffer.getvalue().decode("ascii")
                self.assertIn("returns-clause-case2", text)
                if args:
                    self.assertIn("⟦", json.loads(text)["goals"][0]["statement"])

    def test_signal_exit_preserves_child_status(self):
        report, _ = self.invoke("--json", code=-15, expect=143)
        self.assertEqual(report["bazel_exit_code"], -15)
        self.assertEqual(report["status"], "failed")


if __name__ == "__main__":
    unittest.main()
