"""Exercise the author CLI with local source files and the consumer's catalog reader."""

import contextlib
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

import rattle_pack as pack
import rattle_vendor
from rattle_catalog import parse_catalog
from rattle_init import __version__


PREFIX = "sample_data-1.0.0"
FILENAME = PREFIX + ".zip"


class PackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix="rattle-pack-tests-")))

    def setUp(self):
        self.root = self.workspace / self._testMethodName
        self.root.mkdir()
        self.out = self.root / "dist"
        self.members = {
            "MODULE.bazel": b'module(name = "sample_data", version = "1.0.0")\n',
            "LICENSE": b"Example license\n",
            "NOTICE": b"Attribution\n",
            "codec/wire/BUILD.bazel": b'rattle_library(name = "packet_reader")\n',
            "codec/wire/src/lib.rt": b"pub fn read_byte(x: u8) -> u8 { x }\n",
            "codec/wire/proofs/Lib.antt": b"-- proof configuration\n",
            "BUILD.bazel": b'rattle_library(name = "text_reader")\n',
            "src/lib.rt": b"use packet_reader::read_byte;\n",
            "proofs/Lib.antt": b"-- proof configuration\n",
        }
        for name, body in self.members.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        self.doc = {
            "schema": "rattle-package/1", "module": "sample_data", "version": "1.0.0",
            "libraries": {
                "wire": {"label": "@sample_data//codec/wire:packet_reader",
                         "crate": "packet_reader", "uses": [], "symbol": "read_byte"},
                "text": {"label": "@sample_data//:text_reader", "crate": "text_reader", "uses": ["wire"]},
            },
            "files": list(self.members),
        }

    def invoke(self, *args, out=None, error=False, manifest=None):
        dest = out or self.out
        if manifest is None:
            manifest = self.root / "manifest.json"
            manifest.write_text(json.dumps(self.doc), encoding="utf-8")
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                status = pack.main([str(manifest), "--out", str(dest), *args])
            except SystemExit as exc:
                status = exc.code
        self.assertEqual(status, 2 if error else 0, stderr.getvalue())
        if error:
            self.assertEqual(stdout.getvalue(), "")
            self.assertIn("rattle-pack: error:", stderr.getvalue())
        return stdout.getvalue()

    def test_reproducible_zip_and_consumer_catalog(self):
        (self.root / "unlisted.rt").write_text("not for distribution")
        (self.root / ".env").write_text("private configuration")
        preview = self.invoke("--dry-run")
        self.assertFalse(self.out.exists())
        self.invoke()
        copy = self.root / "another"
        self.doc["files"].reverse()
        (self.root / "src/lib.rt").chmod(0o755)
        self.invoke(out=copy)
        self.assertEqual({p.name for p in self.out.iterdir()}, {FILENAME, "catalog.json"})
        for name in (FILENAME, "catalog.json"):
            self.assertEqual((self.out / name).read_bytes(), (copy / name).read_bytes())
        path = self.out / "catalog.json"
        data = json.loads(path.read_bytes())
        self.assertEqual(data["schema"], "rattle-catalog/1")
        self.assertEqual(data["libraries"], self.doc["libraries"])
        self.assertEqual(data["url"], "./" + FILENAME)
        self.assertEqual(data["strip_prefix"], PREFIX)
        self.assertEqual(data["sha256"], sha256((self.out / FILENAME).read_bytes()).hexdigest())
        self.assertIn(data["sha256"], preview)
        self.assertEqual(data["files"], {k: sha256(v).hexdigest() for k, v in self.members.items()})
        catalog = parse_catalog(data)
        self.assertEqual(catalog.closure(["text"]), ["text", "wire"])
        self.assertIn((self.out / FILENAME).resolve().as_uri(), catalog.override(path))
        with ZipFile(self.out / FILENAME) as archive:
            self.assertEqual(archive.namelist(), [PREFIX + "/" + k for k in sorted(self.members)])
            for name, body in self.members.items():
                entry = archive.getinfo(PREFIX + "/" + name)
                self.assertEqual(entry.compress_type, ZIP_STORED)
                self.assertEqual(entry.date_time, (1980, 1, 1, 0, 0, 0))
                self.assertEqual(entry.external_attr >> 16, stat.S_IFREG | 0o644)
                self.assertEqual(archive.read(entry), body)

    def test_list_and_dry_run_need_no_output_or_writes(self):
        manifest = self.root / "package.json"
        manifest.write_text(json.dumps(self.doc))
        (self.root / "secret.rt").write_text("private")
        original = set(self.root.rglob("*"))
        preview = {}
        for args in (("--list",), ("--list","--json"), ("--dry-run","--json")):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(pack.main([str(manifest), *args]), 0)
            preview[args] = output.getvalue()
        self.assertEqual(set(self.root.rglob("*")), original)
        self.assertEqual(preview[("--list",)].splitlines(), sorted(self.members))
        self.assertEqual(json.loads(preview[("--list","--json")]), sorted(self.members))
        actual = self.invoke("--json")
        self.assertEqual(preview[("--dry-run","--json")], actual)
        self.assertEqual(actual, (self.out/"catalog.json").read_text())

    def test_https_url_is_metadata_only(self):
        url = "https://packages.example.org/releases/" + FILENAME
        with patch("socket.socket", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError):
            self.invoke("--url", url)
        self.assertEqual(json.loads((self.out / "catalog.json").read_bytes())["url"], url)

    def test_bad_urls_and_graph_rejected_before_opening_sources(self):
        with patch.object(pack, "_read_member", side_effect=AssertionError):
            for url in ("./" + FILENAME, "http://example.org/" + FILENAME,
                        "https://user@example.org/" + FILENAME, "https://example.org/other-1.0.0.zip"):
                self.invoke("--url", url, error=True)
            self.doc["libraries"]["wire"]["uses"] = ["text"]
            self.invoke(error=True)
        self.assertFalse(self.out.exists())

    def test_required_layout_and_exact_manifest_schema(self):
        for key in self.members.keys() - {"NOTICE"}:
            self.doc["files"] = [name for name in self.members if name != key]
            self.invoke(error=True)
        self.doc["files"] = list(self.members)
        for edits in ({"schema": "unknown"}, {"extra": "unknown"}, {"files": "LICENSE"},
                      {"files": [None]}, {"files": list(self.members) + ["LICENSE"]}):
            with patch.dict(self.doc, edits):
                self.invoke(error=True)
        self.assertFalse(self.out.exists())

    def test_non_source_and_unsafe_paths(self):
        (self.root / "token.txt").write_text("not a source file")
        with patch.object(pack, "_read_member", side_effect=AssertionError):
            for name in ("token.txt", ".env", "../secret.rt", "/tmp/secret.rt", "src//other.rt",
                         "src/../lib.rt", "src\\other.rt", "src/LIB.rt", "secret.key"):
                self.doc["files"] = [*self.members, name]
                self.invoke(error=True)
        self.assertFalse(self.out.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX links and FIFOs")
    def test_linked_and_nonregular_inputs(self):
        (self.root / "linked").symlink_to(self.root / "src", target_is_directory=True)
        (self.root / "alias.rt").symlink_to(self.root / "src/lib.rt")
        (self.root / "hard.rt").hardlink_to(self.root / "NOTICE")
        os.mkfifo(self.root / "pipe.rt")
        for name in ("linked/lib.rt", "alias.rt", "hard.rt", "pipe.rt"):
            self.doc["files"] = [k for k in self.members if k != "NOTICE"] + [name]
            self.invoke(error=True)
        self.assertFalse(self.out.exists())

    def test_failure_leaves_no_output(self):
        for limit in ("MEMBER_LIMIT", "SOURCE_LIMIT", "CATALOG_LIMIT"):
            with patch.object(rattle_vendor if limit == "MEMBER_LIMIT" else pack, limit, 10):
                self.invoke(error=True)
        self.doc["files"].append("missing.rt")
        self.invoke(error=True)
        self.assertFalse(self.out.exists())

    def test_rejects_duplicate_manifest_keys(self):
        path = self.root / "duplicate.json"
        path.write_text('{"schema": "other", ' + json.dumps(self.doc)[1:])
        self.invoke(manifest=path, error=True)
        self.assertFalse(self.out.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX symlinks")
    def test_linked_manifest_and_dangling_destination(self):
        path = self.root / "project.json"
        path.write_text(json.dumps(self.doc))
        alias = self.root / "manifest-link.json"
        alias.symlink_to(path)
        self.invoke(manifest=alias, error=True)
        self.assertFalse(self.out.exists())
        other = self.root / "other"
        self.out.symlink_to(other, target_is_directory=True)
        self.invoke(manifest=path, error=True)
        self.assertTrue(self.out.is_symlink())
        self.assertFalse(other.exists())

    def test_existing_destination_is_untouched(self):
        self.out.mkdir()
        self.invoke(error=True)
        marker = self.out / FILENAME
        marker.write_bytes(b"original")
        self.invoke("--dry-run", error=True)
        self.invoke(error=True)
        self.assertEqual(marker.read_bytes(), b"original")
        self.assertEqual(list(self.out.iterdir()), [marker])

    def test_version(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as stopped:
            pack.main(["--version"])
        self.assertEqual(stopped.exception.code, 0)
        self.assertEqual(output.getvalue().strip(), "rattle-pack " + __version__)


if __name__ == "__main__":
    unittest.main()
