"""The registry client must turn data into pins without running an install script."""
from contextlib import chdir, redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import rattle_init as init
import rattle_lock as lock
import rattle_pack as pack
import rattle_stack as stack

SOURCE = "https://github.com/example/packet-data"
SAMPLE = Path(__file__).resolve().parent / "examples/sample_data/rattle-package.json"


class RegistryClientTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        ctx = chdir(temp.name)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.path = Path("mirror/index.json")
        self.index = {"schema": "rattlestack-index/1", "packages": [], "modules": {}}
        _, _, data = pack._build(SAMPLE, SOURCE + "/releases/download/v1.0.0/sample_data-1.0.0.zip")
        self.sample = json.loads(data)
        self.add_source(self.sample, SOURCE, "packet")
        self.add_source(init._core_package(tuple(init.LIBRARIES)), "https://github.com/rattle-stack/core", "core")
        self.save()

    def add_source(self, doc, src, prefix):
        module, version = doc["module"], doc["version"]
        folder = self.path.parent / "modules" / module / version
        folder.mkdir(parents=True)
        data = json.dumps(doc).encode()
        (folder / "catalog.json").write_bytes(data)
        release = {"exports": sorted(doc["libraries"]), "catalog_sha256": sha256(data).hexdigest()}
        self.index["modules"][module] = {"source": src, "short": prefix, "yanked": {},
                                         "versions": {version: release}}
        for key, entry in doc["libraries"].items():
            self.index["packages"].append({
                "id": prefix + "-" + key, "name": key, "kind": "library", "version": version,
                "source": src, "module": module, "target": entry["label"], "author": "A. Developer",
                "tags": ["network"], "summary": "Example reader", "license": "MIT",
                "artifact": {"url": doc["url"], "sha256": doc["sha256"]}})

    def save(self):
        self.path.write_text(json.dumps(self.index))

    def cli(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = stack.main(["--index", str(self.path), *args])
        self.assertEqual(status, code, (out.getvalue(), err.getvalue()))
        return out.getvalue() if out.getvalue() else err.getvalue()

    def test_offline_search_and_introspection(self):
        with patch.object(stack, "build_opener", side_effect=AssertionError):
            recs = json.loads(self.cli("search", "Network", "wire", "--json"))
            self.assertEqual([r["id"] for r in recs], ["packet-wire"])
            self.assertEqual(json.loads(self.cli("search", "nobody", "--json")), [])
            selected = json.loads(self.cli("show", "wire@1.0.0", "--json"))
            self.assertEqual(selected["sha256"], self.sample["sha256"])
            self.assertEqual(selected["source"], SOURCE)
            self.assertIn("Unknown version", self.cli("show", "wire@8.0.0", code=2))

    def test_unknown_listing_suggests_ids_without_applying_any_changes(self):
        self.cli("new", "frames", "--with", "binary")
        project = Path("frames")

        def snapshot():
            return {p.relative_to(project): p.read_bytes() for p in project.rglob("*") if p.is_file()}

        before = snapshot()
        args = ["add", "core-bianry", "--project", "frames", "--apply"]
        with patch.object(stack, "verified_catalog", side_effect=AssertionError("unexpected selection")):
            error = self.cli(*args, code=2)
            self.assertIn("Did you mean: core-binary?", error)
            report = json.loads(self.cli(*args, "--json", code=2))
        self.assertEqual(set(report), {"status", "error"})
        self.assertEqual(report["status"], "error")
        self.assertIn("core-binary", report["error"])
        self.assertEqual(before, snapshot())

    def test_listing_suggestions_are_limited_and_stable(self):
        items = {f"example-binary{i}": {"id": f"example-binary{i}", "name": f"binary{i}"}
                 for i in (4, 2, 3, 1)}
        with self.assertRaisesRegex(ValueError, r"example-binary1, example-binary2, example-binary3\?"):
            stack.lookup(items, "example-binary")
        with self.assertRaisesRegex(ValueError, "Try rattle-stack search"):
            stack.lookup(items, "unrelated")

    def test_local_commands_ignore_external_executables_and_do_not_fetch_index(self):
        with (patch.object(stack, "fetch", side_effect=AssertionError),
              patch("subprocess.Popen", side_effect=AssertionError),
              redirect_stdout(io.StringIO())):
            self.assertEqual(stack.main(["new", "app", "--vscode"]), 0)
            with chdir("app"):
                self.assertEqual(stack.main(["lock", "--check"]), 0)
                self.assertEqual(stack.main(["check", "--dry-run"]), 0)
            self.assertEqual(stack.main(["pack", str(SAMPLE), "--list"]), 0)

    def test_audit_does_not_recommend_an_update_that_drops_an_export(self):
        self.cli("new", "frames", "--with", "wire")
        self.index["modules"]["sample_data"]["versions"]["2.0.0"] = {"exports": ["text"]}
        self.save()
        outcome = json.loads(self.cli("audit", "--project", "frames", "--json"))
        self.assertEqual(outcome["packages"][0]["latest"], "1.0.0")

    def test_two_module_project_and_nonmutating_default(self):
        self.cli("new", "frames", "--with", "binary")
        def snapshot():
            return {p.name: p.read_bytes() for p in Path("frames").rglob("*") if p.is_file()}
        before = snapshot()
        args = ["add", "packet-wire@1.0.0", "--project", "frames", "--json"]
        preview = json.loads(self.cli(*args))
        self.assertEqual(preview["status"], "dry_run")
        self.assertEqual(before, snapshot())
        self.assertEqual(json.loads(self.cli(*args, "--apply"))["status"], "applied")
        self.assertEqual(before["lib.rt"], snapshot()["lib.rt"])
        self.assertEqual(json.loads(self.cli(*args, "--apply"))["status"], "unchanged")
        self.assertEqual(lock.check_project(Path("frames"))["direct"],
                         ["rattlestack_core:binary", "sample_data:wire"])
        before = snapshot()
        with patch.object(stack, "fetch", side_effect=AssertionError):
            self.assertEqual(json.loads(self.cli("why", "bytes", "--project", "frames", "--json"))["paths"],
                             [["binary", "bytes"]])
            self.assertIn("direct", self.cli("why", "sample_data:wire", "--project", "frames"))
            self.assertIn("not in", self.cli("why", "text", "--project", "frames", code=2))
        report = json.loads(self.cli("audit", "--project", "frames", "--json"))
        self.assertEqual([p["status"] for p in report["packages"]], ["matched", "matched"])
        self.assertEqual(before, snapshot())

    def test_catalog_corruption_and_unsafe_source_are_rejected(self):
        path = self.path.parent / "modules/sample_data/1.0.0/catalog.json"
        path.write_bytes(path.read_bytes() + b" ")
        self.assertIn("checksum", self.cli("new", "bad", "--with", "wire", code=2))
        self.assertFalse(Path("bad").exists())
        for url in ["./local.zip", "https://github.com/another/author/releases/download/v1.0.0/p-1.0.0.zip"]:
            self.sample["url"] = url
            data = json.dumps(self.sample).encode()
            path.write_bytes(data)
            self.index["modules"]["sample_data"]["versions"]["1.0.0"]["catalog_sha256"] = sha256(data).hexdigest()
            self.save()
            self.cli("new", "bad", "--with", "wire", code=2)
            self.assertFalse(Path("bad").exists())

    def test_identity_cannot_move_silently(self):
        self.index["modules"]["sample_data"]["source"] = "https://github.com/another/project"
        self.save()
        self.assertIn("identity", self.cli("show", "wire", code=2))

    def test_withdrawal_blocks_selection_and_reports_existing_pin(self):
        self.cli("new", "frames", "--with", "wire")
        pin = Path("frames/rattle.lock").read_bytes()
        self.index["modules"]["sample_data"]["yanked"] = {"1.0.0": "Wrong release"}
        self.save()
        self.assertIn("withdrawn", self.cli("new", "bad", "--with", "wire", code=2))
        self.assertFalse(Path("bad").exists())
        result = json.loads(self.cli("audit", "--project", "frames", "--json", code=1))
        self.assertEqual(result["packages"][0]["status"], "withdrawn")
        self.assertEqual(Path("frames/rattle.lock").read_bytes(), pin)

    def test_modified_lock_source_returns_attention(self):
        self.cli("new", "frames", "--with", "wire")
        path = self.path.parent / "modules/sample_data/1.0.0/catalog.json"
        changed = json.dumps(dict(self.sample, sha256="1" * 64)).encode()
        path.write_bytes(changed)
        self.index["modules"]["sample_data"]["versions"]["1.0.0"]["catalog_sha256"] = sha256(changed).hexdigest()
        self.save()
        self.assertIn("changed", self.cli("audit", "--project", "frames", code=1))

    def test_duplicate_paths_and_arguments(self):
        self.cli("--index", str(self.path), "search", code=2)
        self.cli("new", "bad", "--with", "wire", "--with", "binary", code=2)
        self.cli("add", "wire", "--project", "first", "--project", "second", "--apply", code=2)
        self.assertFalse(Path("bad").exists())
        self.index["packages"].append(self.index["packages"][0])
        self.save()
        self.assertIn("Duplicate", self.cli("search", code=2))
        self.path.write_bytes(b'{"schema":1,"schema":2}')
        self.assertIn("Duplicate", self.cli("search", code=2))

    def test_metadata_size_and_terminal_control(self):
        self.index["packages"][0]["summary"] = "\x1b[31mred"
        self.save()
        self.cli("search", code=2)
        self.path.write_bytes(b"A" * (stack.LIMIT + 1))
        self.assertIn("1 MiB", self.cli("search", code=2))

    def test_no_network_redirects(self):
        with self.assertRaisesRegex(ValueError, "redirect"):
            stack.DirectOnly().redirect_request(None, None, 302, "", {}, "https://unrelated.invalid")

    def test_no_linked_middle_directory(self):
        path = self.path.parent / "modules/sample_data"
        original = path.with_name("original")
        path.rename(original)
        try:
            path.symlink_to(original.resolve(), target_is_directory=True)
        except OSError:
            self.skipTest("Platform disallows directory links")
        self.cli("new", "bad", "--with", "wire", code=2)
        self.assertFalse(Path("bad").exists())

    def test_selector_cannot_change_lookup_path(self):
        for bad in ("@1.0.0", "wire@../x", "wire@@1.0.0", "wire@01.2.3", "wire@"):
            self.cli("show", bad, code=2)
        self.assertEqual(json.loads(self.cli("show", "packet-wire", "--json"))["id"], "packet-wire")
