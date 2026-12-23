"""Read-only release comparisons with real ZIPs, damaged inputs and an offline mirror."""
from contextlib import chdir, redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import rattle_init as init
import rattle_pack as pack
import rattle_preview as preview
import rattle_stack as stack

BASE = Path(__file__).resolve().parent
SOURCE = "https://github.com/example/packets"


def release(name, version, code, *, remote=False):
    path = Path(name)
    src = path / "data"
    shutil.copytree(BASE / "examples/sample_data", src)
    manifest = src / "rattle-package.json"
    doc = json.loads(manifest.read_bytes())
    doc["version"] = version
    manifest.write_text(json.dumps(doc))
    (src / "MODULE.bazel").write_text(f'module(name = "sample_data", version = "{version}")\n')
    (src / "codec/wire/src/lib.rt").write_bytes(code.encode("utf-8"))
    url = f"{SOURCE}/releases/download/v{version}/sample_data-{version}.zip" if remote else None
    filename, payload, raw = pack._build(manifest, url)
    (path / filename).write_bytes(payload)
    out = path / "catalog.json"
    out.write_bytes(raw)
    return out, path / filename


def mirror(before, after):
    versions = {}
    for path in (before, after):
        raw = path.read_bytes()
        doc = json.loads(raw)
        version = doc["version"]
        dest = Path("mirror/modules/sample_data") / version
        dest.mkdir(parents=True)
        (dest / "catalog.json").write_bytes(raw)
        versions[version] = {"exports": sorted(doc["libraries"]), "catalog_sha256": sha256(raw).hexdigest()}
    row = {"id": "sample-wire", "module": "sample_data", "name": "wire", "source": SOURCE,
           "author": "Example", "tags": [], "kind": "library", "license": "MIT", "summary": "Example",
           "version": version, "target": doc["libraries"]["wire"]["label"],
           "artifact": {key: doc[key] for key in ("url", "sha256")}}
    index = {"schema": "rattlestack-index/1", "packages": [row],
             "modules": {"sample_data": dict(source=SOURCE, short="sample", versions=versions, yanked={})}}
    out = Path("mirror/index.json")
    out.write_text(json.dumps(index))
    return out


def snapshot():
    return {str(p): (p.lstat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in Path(".").rglob("*")}


class PreviewTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        if (BASE.parent / "contracts/rattle_contracts.py").is_file():
            self.enterContext(patch.object(sys, "path", [str(BASE.parent / "contracts"), *sys.path]))
        for call in ("socket.getaddrinfo", "socket.socket.connect", "subprocess.Popen", "rattle_stack.build_opener"):
            self.enterContext(patch(call, side_effect=AssertionError(call)))
        self.old, self.zip1 = release("one", "1.0.0", preview.DEMO_BEFORE)
        self.new, self.zip2 = release("two", "2.0.0", preview.DEMO_AFTER)

    def cli(self, *args, status=0, index=None, text=False):
        start = snapshot()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = stack.main([*(["--index", str(index)] if index else []),
                             "preview", *map(str, args), *([] if text else ["--json"])])
        self.assertEqual(rc, status, (out.getvalue(), err.getvalue()))
        self.assertEqual(start, snapshot())
        if text:
            return out.getvalue() or err.getvalue()
        self.assertEqual(err.getvalue(), "")
        data = json.loads(out.getvalue())
        if status == 2:
            self.assertEqual(set(data), {"status", "error"})
            self.assertEqual(data["status"], "error")
        return data

    def test_demo_agrees_with_canonical_examples_and_needs_no_files(self):
        for side, value in (("before", preview.DEMO_BEFORE), ("after", preview.DEMO_AFTER)):
            file = BASE.parent / f"contracts/examples/{side}.rt"
            if file.is_file():
                self.assertEqual(file.read_text(encoding="utf-8"), value)
        doc = self.cli("--demo")
        self.assertTrue(doc["demo"])
        self.assertIsNone(doc["before"])
        self.assertIn("reserve(15, 1)", self.cli("--demo", text=True))
        self.cli("--demo", self.new, status=2)

    def test_compare_actual_archives_and_reverse(self):
        doc = self.cli(self.old, self.new)
        self.assertEqual(doc["schema"], "rattle-preview/1")
        self.assertFalse(doc["demo"])
        self.assertEqual(doc["before"]["files_verified"], 9)
        self.assertEqual(doc["before"]["sha256"], sha256(self.zip1.read_bytes()).hexdigest())
        funcs = doc["functions"]
        self.assertEqual((funcs["unchanged"], funcs["modified"]), (2, 1))
        change, = funcs["changes"]
        self.assertEqual(change["name"], "reserve")
        self.assertEqual(change["fields"], ["requires", "ensures"])
        self.assertEqual(change["before"]["line"], 2)
        self.assertIn("≤ 16", change["before"]["text"])
        self.assertIn("≤ 15", change["after"]["text"])
        reverse = self.cli(self.new, self.old)
        self.assertEqual(reverse["functions"]["changes"][0]["after"], change["before"])
        shown = self.cli(self.old, self.new, text=True)
        self.assertIn("requires room", shown)
        self.assertIn("ensures lower", shown)

    def test_only_body_changed_still_shows_file(self):
        path, _ = release("body", "2.0.1", preview.DEMO_BEFORE.replace("\n    16\n", "\n    15\n"))
        doc = self.cli(self.old, path)
        self.assertEqual(doc["functions"]["changes"], [])
        self.assertIn("codec/wire/src/lib.rt", self.cli(self.old, path, text=True))

    def test_import_change_is_distinct_from_contract_edit(self):
        path, _ = release("context", "2.1.0", "ghost { from Foo.useful use value };\n" + preview.DEMO_BEFORE)
        doc = self.cli(self.old, path)
        self.assertEqual(doc["context"][0]["category"], "ghost")
        self.assertEqual(doc["functions"]["modified"], 0)

    def test_removed_export_without_deleted_source(self):
        data = json.loads(self.new.read_bytes())
        data["libraries"].pop("text")
        self.new.write_text(json.dumps(data))
        delta, = self.cli(self.old, self.new)["exports"]
        self.assertEqual((delta["library"], delta["kind"]), ("text", "removed"))
        self.assertEqual(delta["before"]["crate"], "text_reader")

    def test_malformed_last_declaration_withholds_entire_report(self):
        for i, snippet in enumerate(("pub fn", "fn", "pub", "pub fn incomplete(")):
            path, _ = release("bad" + str(i), f"3.0.{i}", snippet)
            doc = self.cli(self.old, path, status=2)
            self.assertIn("after", doc["error"])
            self.assertIn("lib.rt", doc["error"])

    def test_missing_reader_does_not_disable_other_commands(self):
        with patch.dict(sys.modules, {"rattle_contracts": None}):
            self.assertIn("pip install", self.cli("--demo", status=2)["error"])
            with redirect_stdout(io.StringIO()):
                self.assertEqual(stack.main(["new", "demo", "--dry-run"]), 0)

    def test_reject_same_version_bad_catalog_mismatched_module_and_excess_flags(self):
        self.cli(self.old, self.old, status=2)
        self.cli(self.old, self.new, "--before-zip", self.zip1, status=2)
        self.cli(self.old, self.new, "--after-zip", "one", "--after-zip", "two", status=2)
        raw = self.new.read_text()
        self.new.write_text(raw.replace("sample_data", "other_data"))
        self.assertIn("same module", self.cli(self.old, self.new, status=2)["error"])
        self.new.write_text(raw.replace("{", '{"version":"9.0.0",', 1))
        self.assertIn("Duplicate", self.cli(self.old, self.new, status=2)["error"])

    def test_damaged_second_zip_and_missing_inventory(self):
        self.zip2.write_bytes(self.zip2.read_bytes() + b"changed")
        self.assertIn("after ZIP", self.cli(self.old, self.new, status=2)["error"])
        doc = json.loads(self.old.read_bytes())
        doc.pop("files")
        self.old.write_text(json.dumps(doc))
        self.assertIn("inventory", self.cli(self.old, self.new, status=2)["error"])

    def test_altered_file_digest_and_incomplete_core_snapshot(self):
        doc = json.loads(self.new.read_bytes())
        doc["files"]["LICENSE"] = "0" * 64
        self.new.write_text(json.dumps(doc))
        self.assertIn("ZIP member", self.cli(self.old, self.new, status=2)["error"])
        spec = init._core_package(("bytes",))
        spec["files"] = {"LICENSE": "0" * 64}
        with self.assertRaisesRegex(ValueError, "complete before Core"):
            preview._sources("before", preview.parse_catalog(spec), None, Path("unused.zip"))

    def test_added_removed_and_public_to_private(self):
        code = preview.DEMO_BEFORE.replace("pub fn reserve", "fn reserve") + "\npub fn k() -> u8 { 1 }\n"
        path, _ = release("rev", "2.1.0", code)
        data = self.cli(self.old, path)["functions"]
        self.assertEqual([data[k] for k in ("added", "removed", "modified", "unchanged")], [1, 1, 0, 2])

    def test_project_must_match_before_and_source_stays_untouched(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(init.main(["app", "--catalog", str(self.old), "--with", "wire"]), 0)
        Path("app/src/lib.rt").write_text("use packet_reader::reserve;\nfn main(){reserve(4, 2);}\n")
        self.assertEqual(self.cli(self.old, self.new, "--project", "app")["caller"]["mentions"],
                         [{"line": 1, "name": "reserve"}, {"line": 2, "name": "reserve"}])
        self.cli(self.new, self.old, "--project", "app", status=2)

    def test_explicit_https_copies_and_reviewed_index_only(self):
        old, first = release("network1", "1.1.0", preview.DEMO_BEFORE, remote=True)
        new, second = release("network2", "2.1.0", preview.DEMO_AFTER, remote=True)
        index = mirror(old, new)
        opts = ["--before-zip", first, "--after-zip", second]
        ids = ["sample-wire@1.1.0", "sample-wire@2.1.0"]
        self.assertIn("--before-zip", self.cli(old, new, status=2)["error"])
        self.assertEqual(self.cli(old, new, *opts), self.cli(*ids, *opts, index=index))
        self.cli(ids[0], "sample-wire", *opts, index=index, status=2)
        data = json.loads(index.read_bytes())
        entry = data["modules"]["sample_data"]
        entry["yanked"]["2.1.0"] = "withdrawn"
        index.write_text(json.dumps(data))
        self.assertIn("withdrawn", self.cli(*ids, *opts, index=index, status=2)["error"])
        entry["yanked"] = {}
        entry["versions"]["1.1.0"]["catalog_sha256"] = "0" * 64
        index.write_text(json.dumps(data))
        self.assertIn("checksum", self.cli(*ids, *opts, index=index, status=2)["error"])

    def test_control_sequences_cannot_change_terminal(self):
        self.assertEqual(preview._printable("a\x1b[2J"), r"a\x1b[2J")
        self.assertEqual(preview._printable("a\u202eb"), r"a\u202eb")


if __name__ == "__main__":
    unittest.main()
