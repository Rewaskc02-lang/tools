"""Exercise public package edits and lock enforcement offline, including interrupted writes."""

from contextlib import chdir, redirect_stderr, redirect_stdout
import io
import json
import os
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


SAMPLE = Path(__file__).resolve().parent / "examples/sample_data/rattle-package.json"
PROJECT = Path("frames")
LOCAL = Path("café exports/catalog.json")
VENDOR = Path("vendor/sample_data-1.0.0")
WIRE = "@sample_data//codec/wire:packet_reader"
DIRECT = ["rattlestack_core:binary", "sample_data:wire"]
CLOSURE = sorted(DIRECT + ["rattlestack_core:bytes"])
MANAGED = ("MODULE.bazel", "BUILD.bazel", "rattle.lock")


def snapshot(path, *, times=False):
    result = {}
    for item in path.rglob("*"):
        contents = item.read_bytes() if item.is_file() else None
        result[item.relative_to(path).as_posix()] = ((contents, item.stat().st_mtime_ns)
                                                    if times else contents)
    return result


def hosted(module="other", **overrides):
    """Additional metadata-only catalog with a transitive export and an unused one."""
    spec = {
        "schema": "rattle-catalog/1", "module": module, "version": "2.0.0",
        "sha256": "ad" * 32, "strip_prefix": f"{module}-2.0.0",
        "url": f"https://example.org/v2.0.0/{module}.zip",
        "libraries": {
            "frames": {"crate": "frame_reader", "label": f"@{module}//packet:frame_reader",
                       "symbol": "read_u24_be", "uses": ["base"]},
            "base": {"crate": "local_bytes", "label": f"@{module}//:local_bytes", "uses": []},
            "unused": {"crate": "unused", "label": f"@{module}//:unused", "uses": []},
        },
    }
    return {**spec, **overrides}


class MultipleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(self.root))
        for api in ("socket.getaddrinfo", "socket.socket.connect", "urllib.request.urlopen",
                    "subprocess.Popen", "os.system"):
            blocked = self.enterContext(patch(api, side_effect=AssertionError(api)))
            self.addCleanup(blocked.assert_not_called)
        self.cli(pack, SAMPLE, "--out", LOCAL.parent)
        self.cli(init, PROJECT, "--with", "binary", "--vscode")

    def cli(self, tool, *args, fail=False):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stderr(stderr), redirect_stdout(stdout):
            try:
                result = tool.main(list(map(str, args)))
            except SystemExit as exc:
                result = exc.code
        self.assertEqual(result, 2 if fail else 0, stderr.getvalue() or stdout.getvalue())
        if "--json" in args:
            self.assertEqual(stderr.getvalue(), "")
            return json.loads(stdout.getvalue())
        return stderr.getvalue() if fail else stdout.getvalue()

    def edit(self, *names, catalog=LOCAL, project=PROJECT, preview=False, fail=False):
        mode = "--dry-run" if preview else "--apply"
        args = ("--catalog", catalog) if catalog else ()
        report = self.cli(add, "--project", project, *args, mode, *names, "--json", fail=fail)
        self.assertEqual(report["schema"], "rattle-add-edit/1")
        if fail:
            self.assertEqual(report["status"], "error")
            self.assertTrue(report["error"])
        return report

    def test_mixed_preview_migration_and_idempotence(self):
        for path in ("src/lib.rt", "proofs/Lib.antt", "README.md"):
            with (PROJECT / path).open("ab") as stream:
                stream.write(b"// user's local edits\n")
        (PROJECT / "MODULE.bazel.lock").write_bytes(b'{"existing":"Bazel resolution"}\n')
        before = snapshot(PROJECT, times=True)
        old_lock = before["rattle.lock"][0]
        old_package = old_lock.split(b'"package": ', 1)[1].split(b',\n  "project"', 1)[0]
        preview = self.edit("wire", "wire", preview=True)
        self.assertEqual(preview["status"], "dry_run")
        self.assertTrue(preview["sha256_checked"])
        self.assertEqual(preview["deps"], [WIRE])
        self.assertEqual(preview["imports"], ["use packet_reader::read_u24_be;"])
        self.assertEqual(preview["closure"], ["wire"])
        self.assertIn("local_path_override", preview["diff"])
        self.assertEqual(before, snapshot(PROJECT, times=True))
        applied = self.edit("sample_data:wire")
        self.assertEqual(applied, dict(preview, status="applied"))
        after = snapshot(PROJECT, times=True)
        changed = {name for name, pair in after.items() if before.get(name) != pair and pair[0] is not None}
        self.assertEqual(changed, set(preview["changed_files"]))
        self.assertEqual(len(changed), 13)
        self.assertTrue(after["MODULE.bazel"][0].startswith(before["MODULE.bazel"][0]))
        self.assertIn(old_package, after["rattle.lock"][0])
        self.assertNotIn(str(self.root).encode(), after["rattle.lock"][0])
        self.assertEqual(after[".gitattributes"][0], b"vendor/** -text\n")
        self.assertEqual(after["BUILD.bazel"][0].decode(), init._build_labels("frames", (init.label("binary"), WIRE)))
        for name in set(before) - set(MANAGED):
            self.assertEqual(before[name], after[name])
        self.assertEqual(self.edit("wire")["status"], "unchanged")
        self.assertEqual(self.edit("wire", preview=True)["changed_files"], [])
        self.assertEqual(after, snapshot(PROJECT, times=True))

    def test_relocation_tree_and_offline_locked_preview(self):
        self.edit("wire")
        tree = self.cli(lock, "--project", PROJECT)
        for item in (f"rattlestack_core {init.CORE_VERSION}", "sample_data 1.0.0", WIRE, init.label("bytes")):
            self.assertIn(item, tree)
        self.assertNotIn("text_reader", tree)
        report = self.cli(lock, "--project", PROJECT, "--check", "--catalog", LOCAL, "--json")
        self.assertEqual(report["schema"], "rattle-lock-check/2")
        self.assertEqual(report["direct"], DIRECT)
        self.assertEqual(report["closure"], CLOSURE)
        self.assertEqual(report["vendored_files"], 9)
        self.assertEqual([p["catalog_compared"] for p in report["packages"]], [False, True])
        self.assertEqual(self.cli(add, "--project", PROJECT, "--check", "--json")["target"], "//:frames")
        shutil.copytree(PROJECT, "clone")
        LOCAL.parent.rename("unavailable")
        with chdir("clone"):
            self.assertEqual(self.cli(lock, "--json")["closure"], CLOSURE)
            self.assertIn("MODULE.bazel.lock", self.cli(check, "--locked", "--dry-run", fail=True))
            Path("MODULE.bazel.lock").write_bytes(b"{}\n")
            before = snapshot(Path("."), times=True)
            result = self.cli(check, "--locked", "--dry-run", "--json")
            self.assertIn("--lockfile_mode=error", result["command"])
            self.assertEqual(before, snapshot(Path("."), times=True))
            (VENDOR / "codec/text/src/lib.rt").write_text("changed unselected export")
            for args in ([], ["--locked"], ["--target", "//:frames"]):
                result = self.cli(check, *args, "--json", fail=True)
                self.assertIn("Changed vendored", result["error"])
                self.assertIsNone(result["bazel_exit_code"])

    def test_direction_of_addition_and_repeated_additions_are_deterministic(self):
        self.edit("wire")
        forward = snapshot(PROJECT)
        Path("reverse").mkdir()
        with chdir("reverse"):
            self.cli(init, PROJECT, "--catalog", Path("..") / LOCAL, "--with", "wire")
            self.cli(add, "--project", PROJECT, "binary", fail=True)
            self.edit("binary", catalog=None, preview=True)
            self.edit("rattlestack_core:binary", catalog=None)
            for name in MANAGED:
                self.assertEqual((PROJECT / name).read_bytes(), forward[name])
        inventory = snapshot(PROJECT / "vendor", times=True)
        expanded = self.edit("text")
        self.assertEqual(expanded["changed_files"], ["BUILD.bazel", "rattle.lock"])
        self.assertEqual(expanded["direct"], ["text", "wire"])
        self.edit("linear", catalog=None)
        report = lock.check_project(PROJECT)
        self.assertEqual(report["closure"], sorted(CLOSURE + ["sample_data:text",
                         "rattlestack_core:linear", "rattlestack_core:math"]))
        self.assertEqual(inventory, snapshot(PROJECT / "vendor", times=True))

    def test_empty_v1_remains_compatible_and_crlf_is_preserved(self):
        self.cli(init, "empty")
        self.edit("wire", project="empty")
        self.assertEqual(lock.check_project(Path("empty"))["direct"], ["wire"])
        self.assertEqual(json.loads(Path("empty/rattle.lock").read_bytes())["schema"], "rattle-lock/1")
        for name in ("rattle.lock", "MODULE.bazel"):
            path = PROJECT / name
            path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.edit("wire")
        for name in ("rattle.lock", "MODULE.bazel"):
            self.assertNotIn(b"\n", (PROJECT / name).read_bytes().replace(b"\r\n", b""))
        self.assertNotIn(b"\r", (PROJECT / "BUILD.bazel").read_bytes())
        self.assertEqual(lock.check_project(PROJECT)["closure"], CLOSURE)

    def test_explicit_modes_and_catalog_boundaries(self):
        flags = ("--catalog", LOCAL)
        before = snapshot(Path("."), times=True)
        for args in (("wire",), ("--apply", "wire"), ("--dry-run", "wire"),
                     ("--project", PROJECT, "wire"), ("--project", PROJECT, "--apply"),
                     ("--project", PROJECT, "--apply", "binary"),
                     ("--project", PROJECT, "--apply", "rattlestack_core:binary"),
                     ("--project", PROJECT, "--apply", "wire", "--dry-run"),
                     ("--project", PROJECT, "--apply", "wire", "--catalog", LOCAL),
                     ("--project", PROJECT, "--apply", "wire", "--project", "."),
                     ("--project", PROJECT, "--list"), ("--project", PROJECT, "--print", "wire")):
            with self.subTest(args=args):
                self.assertIn("error", self.cli(add, *flags, *args, "--json", fail=True))
        self.cli(add, *flags, "--print", "wire")
        self.cli(add, *flags, "--list")
        self.assertEqual(before, snapshot(Path("."), times=True))

    def test_three_modules_and_comparing_multiple_catalogs(self):
        self.edit("wire")
        other = Path("extra.json")
        other.write_text(json.dumps(hosted("a.tools-codec")))
        added = self.edit("frames", catalog=other)
        self.assertEqual(added["closure"], ["base", "frames"])
        self.assertEqual(added["deps"], ["@a.tools-codec//packet:frame_reader"])
        self.assertEqual(added["qualified"], ["frame_reader::read_u24_be"])
        self.assertEqual(added["imports"], [])
        self.assertFalse(added["sha256_checked"])
        flags = ("--project", PROJECT, "--json", "--catalog", LOCAL, "--catalog")
        result = self.cli(lock, *flags, other)
        self.assertEqual(result["closure"], sorted(CLOSURE + ["a.tools-codec:base", "a.tools-codec:frames"]))
        self.assertEqual([x["catalog_compared"] for x in result["packages"]], [True, False, True])
        self.cli(lock, *flags, LOCAL, fail=True)
        self.assertNotIn("unused", (PROJECT / "rattle.lock").read_text())
        self.assertNotIn("local_bytes", (PROJECT / "BUILD.bazel").read_text())
        self.assertEqual(self.edit("frames", catalog=other)["status"], "unchanged")

    def test_separately_packed_third_party_tree_preserves_the_first_vendor(self):
        self.edit("wire")
        original = snapshot(PROJECT / VENDOR, times=True)
        publisher = Path("echo author")
        publisher.mkdir()
        sources = {
            "MODULE.bazel": 'module(name = "relay", version = "1.2.3")\n\nbazel_dep(name = "rattle")\n',
            "LICENSE": "Test fixture\n", "BUILD.bazel": init._build_labels("echo_u8", ()),
            "src/lib.rt": init._SOURCE.replace("identity", "echo").replace("u16", "u8"),
            "proofs/Lib.antt": init._PROOFS,
        }
        init._write(publisher, sources)
        manifest = publisher / "rattle-package.json"
        manifest.write_text(json.dumps({
            "schema": "rattle-package/1", "module": "relay", "version": "1.2.3",
            "libraries": {"echo": {"crate": "echo_u8", "label": "@relay//:echo_u8",
                                   "uses": [], "symbol": "echo"}},
            "files": sorted(sources),
        }))
        self.cli(pack, manifest, "--out", "independent")
        applied = self.edit("echo", catalog="independent/catalog.json")
        self.assertEqual(applied["imports"], ["use echo_u8::echo;"])
        self.assertEqual(original, snapshot(PROJECT / VENDOR, times=True))
        self.assertEqual(lock.check_project(PROJECT)["vendored_files"], 14)
        self.assertEqual(lock.check_project(PROJECT)["closure"], sorted(CLOSURE + ["relay:echo"]))
        for name, contents in sources.items():
            self.assertEqual((PROJECT / "vendor/relay-1.2.3" / name).read_bytes(), contents.encode())

    def test_library_shadowing_requires_qualification_and_crate_collisions_are_refused(self):
        other = Path("shadow.json")
        doc = hosted()
        libs = doc["libraries"]
        libs["binary"] = libs.pop("frames")
        libs["binary"]["symbol"] = "read_u16_be"
        other.write_text(json.dumps(doc))
        error = self.edit("binary", catalog=other, fail=True)
        self.assertIn("other:binary", error["error"])
        for clash in ("stack_bytes", "stack_binary", "frames"):
            bad = hosted()
            bad["libraries"]["base"].update(crate=clash, label=f"@other//:{clash}")
            other.write_text(json.dumps(bad))
            self.assertIn("crate", self.edit("frames", catalog=other, fail=True)["error"].lower())
        other.write_text(json.dumps(doc))
        added = self.edit("other:binary", catalog=other)
        self.assertEqual(added["qualified"], ["frame_reader::read_u16_be"])
        self.assertEqual(lock.check_project(PROJECT)["direct"], ["other:binary", "rattlestack_core:binary"])
        self.edit("binary", catalog=None, fail=True)
        self.assertEqual(self.edit("rattlestack_core:binary", catalog=None)["status"], "unchanged")

    def test_conflicting_version_digest_source_or_old_metadata_never_changes_a_pin(self):
        other = Path("other.json")
        other.write_text(json.dumps(hosted()))
        self.edit("frames", catalog=other)
        before = snapshot(PROJECT, times=True)
        graph = hosted()["libraries"]
        graph["frames"]["symbol"] = "new_reader"
        for doc in (hosted(version="2.0.1", url="https://example.org/v2.0.1/other.zip"),
                    hosted(sha256="ab" * 32), hosted(strip_prefix="different"),
                    hosted(url="https://other.example.org/v2.0.0/other.zip"), hosted(libraries=graph)):
            other.write_text(json.dumps(doc))
            for preview in (True, False):
                self.edit("base", catalog=other, preview=preview, fail=True)
            self.cli(lock, "--project", PROJECT, "--catalog", other, fail=True)
            self.assertEqual(before, snapshot(PROJECT, times=True))
        self.assertEqual(lock.check_project(PROJECT)["packages"][0]["sha256"], "ad" * 32)

    def test_edited_or_malformed_v2_is_never_repaired_or_built(self):
        self.edit("wire")
        with chdir(PROJECT):
            path = Path("rattle.lock")
            doc = json.loads(path.read_bytes())
            for change in ({"schema": "rattle-lock/3"}, {"packages": {}}, {"packages": [[], []]},
                           {"packages": [{"module": []}, {}]}, {"packages": doc["packages"][:1]},
                           {"packages": doc["packages"][::-1]}, {"packages": doc["packages"] * 2},
                           {"direct": DIRECT + ["unknown:module"]}, {"direct": DIRECT[::-1]},
                           {"direct": ["binary", "wire"]}, {"direct": [[], 42]},
                           {"direct": DIRECT + DIRECT}, {"extra": True}):
                path.write_text(json.dumps({**doc, **change}))
                before = snapshot(Path("."), times=True)
                self.cli(check, "--json", fail=True)
                self.cli(lock, "--check", fail=True)
                self.edit("wire", project=".", catalog=Path("..") / LOCAL, fail=True)
                self.assertEqual(before, snapshot(Path("."), times=True))

    def test_read_only_custom_and_occupied_paths_fail_before_writing(self):
        for i, name in enumerate((*MANAGED, ".gitattributes", VENDOR.as_posix(), "Vendor")):
            root = Path(f"custom{i}")
            shutil.copytree(PROJECT, root)
            path = root / name
            if name in MANAGED:
                with path.open("ab") as contents:
                    contents.write(b"\n")
            elif name == ".gitattributes":
                path.write_bytes(b"*.rt text\n")
            else:
                path.mkdir(parents=True)
            before = snapshot(root, times=True)
            self.edit("wire", project=root, fail=True)
            self.assertEqual(before, snapshot(root, times=True))
        path = PROJECT / "rattle.lock"
        mode = path.stat().st_mode
        try:
            path.chmod(0o444)
            before = snapshot(PROJECT, times=True)
            self.edit("wire", preview=True)
            self.assertIn("read-only", self.edit("wire", fail=True)["error"])
            self.assertEqual(before, snapshot(PROJECT, times=True))
        finally:
            path.chmod(mode)

    @unittest.skipUnless(os.name == "posix", "POSIX links")
    def test_project_vendor_and_metadata_links_cannot_redirect_writes(self):
        outside = Path("unrelated").resolve()
        outside.mkdir()
        sentinel = outside / "keep"
        sentinel.write_bytes(b"private")
        Path("alias").symlink_to(PROJECT)
        self.edit("wire", project="alias", fail=True)
        for i, path in enumerate((Path("vendor"), VENDOR, Path(".gitattributes"),
                                  Path(lock.PENDING), *(Path(key) for key in MANAGED))):
            root = Path(f"symlink{i}")
            shutil.copytree(PROJECT, root)
            dest = root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                dest.rename(root / "original")
            dest.symlink_to(outside if path in (VENDOR, Path("vendor")) else sentinel)
            self.edit("wire", project=root, fail=True)
            self.assertTrue(dest.is_symlink())
            self.assertEqual(snapshot(outside), {"keep": b"private"})

    def test_failed_writes_roll_back_all_files_and_retry_succeeds(self):
        original = add._update
        for i, point in enumerate((lock.PENDING, "MODULE.bazel", ".gitattributes", "BUILD.bazel", "rattle.lock")):
            root = Path(f"interruption{i}")
            shutil.copytree(PROJECT, root)
            if i % 2:
                (root / "vendor/independent").mkdir(parents=True)
                (root / "vendor/independent/keep").write_bytes(b"unrelated")
            before = snapshot(root)

            def fail(path, old, new):
                if path.name == point:
                    raise OSError(f"failure at {point}")
                original(path, old, new)

            with patch.object(add, "_update", side_effect=fail):
                self.assertIn(point, self.edit("wire", project=root, fail=True)["error"])
            self.assertEqual(before, snapshot(root))
            self.assertEqual(lock.check_project(root)["direct"], ["binary"])
            self.edit("wire", project=root)
            self.assertEqual(lock.check_project(root)["closure"], CLOSURE)

    def test_real_replace_failure_and_stale_plans_preserve_edits(self):
        before = snapshot(PROJECT)
        replace = os.replace

        def fail(source, dest):
            if Path(dest).name == "rattle.lock":
                raise OSError("full disk")
            replace(source, dest)

        with patch("os.replace", side_effect=fail):
            self.assertIn("full disk", self.edit("wire", fail=True)["error"])
        self.assertEqual(before, snapshot(PROJECT))
        stale = add.Edit.plan(PROJECT, LOCAL, ("wire",))
        with (PROJECT / "BUILD.bazel").open("ab") as stream:
            stream.write(b"# another writer\n")
        edited = snapshot(PROJECT, times=True)
        with self.assertRaisesRegex(ValueError, "Concurrent"):
            stale.apply()
        self.assertEqual(edited, snapshot(PROJECT, times=True))

    def test_locked_build_rechecks_both_real_files_after_bazel(self):
        self.edit("wire")
        with chdir(PROJECT):
            Path("MODULE.bazel.lock").write_bytes(b"{}\n")

            def build(report):
                report.update(status="passed", exit_code=0, bazel_exit_code=0)
                with Path(changed).open("ab") as stream:
                    stream.write(b"\n")
                return []

            for changed in ("MODULE.bazel.lock", "rattle.lock"):
                with patch.object(check, "_command", return_value=["bazel"]), \
                        patch.object(check, "_build", side_effect=build):
                    result = self.cli(check, "--locked", "--json", fail=True)
                self.assertEqual(result["bazel_exit_code"], 0)
                self.assertIn(changed, result["error"])
                self.assertEqual(result["status"], "failed")

    def test_abrupt_stop_only_resumes_the_exact_edit_and_blocks_bazel(self):
        pending = add.Edit.plan(PROJECT, LOCAL, ("wire",))
        # Model a process that stopped after publishing the vendor tree and changing the module.
        (PROJECT / lock.PENDING).write_text(pending.receipt, newline="")
        init._write(PROJECT, {f"{VENDOR.as_posix()}/{k}": v for k, v in pending.sources.items()})
        (PROJECT / "MODULE.bazel").write_text(pending.after["MODULE.bazel"], newline="")
        before = snapshot(PROJECT, times=True)
        with chdir(PROJECT):
            self.assertIn("Unfinished", self.cli(check, "--json", fail=True)["error"])
            self.cli(lock, "--check", fail=True)
            self.cli(add, "bytes", fail=True)
        self.edit("text", fail=True)
        self.assertTrue(self.edit("wire", preview=True)["resuming"])
        self.assertEqual(before, snapshot(PROJECT, times=True))
        self.assertTrue(self.edit("wire")["resuming"])
        self.assertEqual(lock.check_project(PROJECT)["closure"], CLOSURE)
        self.assertFalse((PROJECT / lock.PENDING).exists())


if __name__ == "__main__":
    unittest.main()
