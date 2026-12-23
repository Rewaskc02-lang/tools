"""Offline release preparation through the public rattle-stack command."""

from contextlib import chdir, redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import rattle_add
import rattle_pack
import rattle_publish
import rattle_stack


EXAMPLE = Path(__file__).resolve().parent / "examples/sample_data"
PACKAGE = Path("author")
MANIFEST = PACKAGE / "rattle-package.json"
SOURCE = "https://github.com/example-team/codec"
BASE = ("prepare", MANIFEST, "--source", SOURCE, "--author", "Example Team",
        "--license", "Apache-2.0", "--prefix", "sample")
OUT = Path("local release")
RELEASE = Path("packages/sample_data/1.0.0")
ARCHIVE = "sample_data-1.0.0.zip"
URL = SOURCE + "/releases/download/v1.0.0/" + ARCHIVE


def snapshot(root):
    return {p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else None, p.stat().st_mtime_ns)
            for p in root.rglob("*")}


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(self.root))
        shutil.copytree(EXAMPLE, PACKAGE)
        for api in ("socket.getaddrinfo", "socket.socket.connect", "urllib.request.urlopen",
                    "subprocess.Popen", "os.system", "rattle_stack.read_index", "rattle_stack.fetch"):
            blocked = self.enterContext(patch(api, side_effect=AssertionError(api)))
            self.addCleanup(blocked.assert_not_called)

    def cli(self, *args, base=BASE, fail=False):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                status = rattle_stack.main(list(map(str, (*base, *args))))
            except SystemExit as exc:
                status = exc.code
        self.assertEqual(status, 2 if fail else 0, err.getvalue() or out.getvalue())
        if "--json" in args:
            self.assertEqual(err.getvalue(), "")
            result = json.loads(out.getvalue())
            if fail:
                self.assertEqual(result["status"], "error")
                self.assertTrue(result["error"])
            return result
        return err.getvalue() if fail else out.getvalue()

    def test_preview_matches_all_bytes_and_preserves_notices_and_licenses(self):
        (PACKAGE / ".private").write_text("unlisted")
        before = snapshot(self.root)
        plan = self.cli("--dry-run", "--json")
        self.assertEqual(plan["schema"], "rattle-stack-prepare/1")
        self.assertEqual(plan["status"], "dry_run")
        self.assertEqual(plan["url"], URL)
        self.assertEqual(plan["packages"], ["sample-text", "sample-wire"])
        self.assertEqual(plan, self.cli("--out", OUT, "--dry-run", "--json"))
        self.assertEqual(before, snapshot(self.root))
        old_source = snapshot(PACKAGE)
        result = self.cli("--out", OUT, "--json")
        self.assertEqual(result, dict(plan, status="prepared"))
        self.assertEqual(old_source, snapshot(PACKAGE))
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertEqual(set(result["files"]), {p.relative_to(OUT).as_posix() for p in OUT.rglob("*") if p.is_file()})
        self.assertEqual({p.name for p in (OUT / RELEASE).iterdir()}, {"catalog.json", "details.json", "MODULE.bazel"})
        filename, payload, metadata = rattle_pack._build(MANIFEST, URL)
        self.assertEqual((OUT / filename).read_bytes(), payload)
        self.assertEqual((OUT / RELEASE / "catalog.json").read_bytes(), metadata)
        self.assertEqual(sha256(metadata).hexdigest(), plan["catalog_sha256"])
        self.assertEqual((OUT / RELEASE / "MODULE.bazel").read_bytes(), (PACKAGE / "MODULE.bazel").read_bytes())
        with ZipFile(OUT / filename) as archive:
            self.assertEqual(sorted(archive.namelist()), sorted("sample_data-1.0.0/" + k for k in plan["members"]))
            self.assertEqual(set(plan["members"]), set(json.loads(MANIFEST.read_bytes())["files"]))
            for name, size in plan["members"].items():
                raw = archive.read("sample_data-1.0.0/" + name)
                self.assertEqual(raw, (PACKAGE / name).read_bytes())
                self.assertEqual(size, len(raw))
                self.assertEqual(sha256(raw).hexdigest(), plan["catalog"]["files"][name])
        sums = (OUT / "SHA256SUMS").read_text().splitlines()
        self.assertEqual(len(sums), 4)
        for line in sums:
            digest, name = line.split("  ")
            self.assertEqual(digest, sha256((OUT / name).read_bytes()).hexdigest())
        self.assertEqual((OUT / "SHA256SUMS").read_bytes(), self._repeat())

    def _repeat(self):
        self.cli("--out", "repeat")
        return Path("repeat/SHA256SUMS").read_bytes()

    def test_metadata_has_honest_scope_and_real_imports(self):
        result = self.cli("--out", OUT, "--json")
        data = json.loads((OUT / RELEASE / "details.json").read_bytes())
        self.assertEqual(result["details"], data)
        self.assertEqual(set(data), {"author", "author_url", "source", "license", "short",
                                     "kind", "libraries", "evidence"})
        self.assertEqual(data["author_url"], "https://github.com/example-team")
        self.assertEqual(data["author"], "Example Team")
        self.assertEqual(data["evidence"]["label"], "Author submission")
        self.assertEqual(data["evidence"]["url"], SOURCE)
        self.assertIn("No build", data["evidence"]["scope"])
        self.assertEqual(data["libraries"]["wire"]["usage"], "use packet_reader::read_u24_be;")
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            status = rattle_add.main(["--catalog", str(OUT / RELEASE / "catalog.json"), "--print", "wire", "--json"])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(stdout.getvalue())["sha256"], result["sha256"])
        human = self.cli("--dry-run")
        for expected in (SOURCE, "Example Team", "NOTICE", "LICENSE", "No builds", result["sha256"],
                         result["catalog_sha256"], "packages/sample_data/1.0.0", rattle_publish.GUIDE):
            self.assertIn(expected, human)

    def test_partial_listing_details_and_full_round_trip(self):
        custom = {
            "kind": "example", "author_url": "https://github.com/example-team",
            "evidence": {"label": "Author report", "scope": "Tested the reader locally.", "url": SOURCE},
            "libraries": {"wire": {"summary": "Decode a 24-bit word.", "tags": ["byte-order", "wire"],
                                  "usage": "use packet_reader::read_u24_be;\nlet n = read_u24_be(0, 1, 2);"}},
        }
        path = Path("details.json")
        path.write_text(json.dumps(custom))
        proposed = self.cli("--details", path, "--dry-run", "--json")
        details = proposed["details"]
        self.assertIn("text", details["libraries"])
        self.assertEqual(details["libraries"]["wire"]["docs"], SOURCE)
        self.assertEqual(details["libraries"]["wire"]["summary"], "Decode a 24-bit word.")
        self.assertEqual(details["evidence"], custom["evidence"])
        path.write_text(json.dumps(details))
        self.assertEqual(proposed, self.cli("--details", path, "--dry-run", "--json"))

    def test_invalid_claims_cannot_replace_original_attribution(self):
        details = Path("invalid.json")
        for row in ({"author": "Imposter"}, {"author_url": "https://github.com/another"},
                    {"source": "https://github.com/another/library"}, {"license": "MIT"},
                    {"short": "outside"}, {"kind": "tool"}, {"unknown": 4},
                    {"libraries": {"other": {}}}, {"libraries": []},
                    {"evidence": {"label": "Checked"}},
                    {"evidence": {"label": "Report", "scope": "Scope", "url": "file:///private"}},
                    {"evidence": {"label": "Report", "scope": "\n", "url": SOURCE}}):
            with self.subTest(row=row):
                details.write_text(json.dumps(row))
                self.cli("--details", details, "--out", OUT, "--json", fail=True)
                self.assertFalse(OUT.exists())
        for raw in (b'{"kind":"library","kind":"example"}', b" " * 1_048_576 + b"{}", b"[]", b"\xff"):
            details.write_bytes(raw)
            self.cli("--details", details, "--out", OUT, "--json", fail=True)
            self.assertFalse(OUT.exists())

    def test_listing_fields_match_the_registry_limits(self):
        for entry in ({"tags": []}, {"tags": [None]}, {"tags": ["bad tag"]}, {"tags": ["x"] * 13},
                      {"docs": "http://example.org"}, {"docs": "https://alice@docs.example.org"},
                      {"docs": "https://example.org/a/%2e%2e/elsewhere"},
                      {"summary": "x" * 261}, {"summary": "bad\x1b[2J"}, {"usage": ""},
                      {"usage": "x" * 1201}, {"unrecognized": True}, None):
            with self.subTest(entry=entry):
                details = Path("details.json")
                details.write_text(json.dumps({"libraries": {"wire": entry}}))
                self.cli("--details", details, "--out", OUT, "--json", fail=True)
                self.assertFalse(OUT.exists())

    def test_invalid_publishers_and_ambiguous_arguments(self):
        for key, value in (("--source", "https://github.com/foo/repo.git"),
                           ("--source", "https://github.com/foo/repo?tag=1"),
                           ("--source", "https://github.com/../secret"),
                           ("--source", "https://github.com.attacker.org/foo/repo"),
                           ("--source", "https://user@github.com/foo/repo"),
                           ("--prefix", "Core_"), ("--prefix", "x" * 33),
                           ("--author", "  "), ("--author", "x\ny"), ("--license", "bad license")):
            base = list(BASE)
            base[base.index(key) + 1] = value
            self.cli("--out", OUT, "--json", base=base, fail=True)
            self.assertFalse(OUT.exists())
        self.cli("--json", fail=True)
        self.cli("--dry-run", "--json", base=("--index", "offline.json", *BASE), fail=True)
        self.cli("--out", OUT, "--out", "different", fail=True)
        self.cli("--prefix", "changed", "--out", OUT, fail=True)
        self.assertFalse(OUT.exists())

    def test_missing_license_nested_modules_and_extra_dependencies_are_refused(self):
        manifest = json.loads(MANIFEST.read_bytes())
        for files in ([f for f in manifest["files"] if f != "LICENSE"],
                      manifest["files"] + ["codec/MODULE.bazel"], manifest["files"] + ["../outside.rt"]):
            (PACKAGE / "codec/MODULE.bazel").write_text("another module")
            MANIFEST.write_text(json.dumps(dict(manifest, files=files)))
            self.cli("--out", OUT, "--json", fail=True)
            self.assertFalse(OUT.exists())
        MANIFEST.write_text(json.dumps(manifest))
        path = PACKAGE / "MODULE.bazel"
        text = path.read_text()
        for contents in (text.replace("1.0.0", "1.0.1"), text + 'bazel_dep(name = "other")\n',
                         text.replace('bazel_dep(name = "rattle")', ""), text + " " * 16384):
            path.write_text(contents)
            self.cli("--out", OUT, "--json", fail=True)
            self.assertFalse(OUT.exists())

    def test_existing_overlapping_and_concurrent_destinations_are_never_changed(self):
        OUT.mkdir()
        keep = OUT / "keep"
        keep.write_bytes(b"unrelated")
        before = snapshot(self.root)
        for dest in (OUT, keep, PACKAGE, PACKAGE / "inside", MANIFEST):
            for mode in ((), ("--dry-run",)):
                self.cli("--out", dest, *mode, "--json", fail=True)
                self.assertEqual(snapshot(self.root), before)
        real_write = rattle_publish._write

        def late(stage, files):
            real_write(stage, files)
            Path("racing").mkdir()
            Path("racing/keep").write_bytes(b"another writer")

        with patch.object(rattle_publish, "_write", side_effect=late):
            self.cli("--out", "racing", "--json", fail=True)
        self.assertEqual(Path("racing/keep").read_bytes(), b"another writer")

    def test_failed_stage_never_exposes_an_incomplete_release(self):
        def fail(stage, files):
            (stage / ARCHIVE).write_bytes(files[ARCHIVE])
            raise OSError("out of space")

        before = snapshot(self.root)
        with patch.object(rattle_publish, "_write", side_effect=fail):
            failure = self.cli("--out", OUT, "--json", fail=True)
        self.assertIn("out of space", failure["error"])
        self.assertEqual(snapshot(self.root), before)

    @unittest.skipUnless(os.name == "posix", "POSIX symlink and hard link behavior")
    def test_linked_files_and_destinations_are_refused(self):
        Path("alias").symlink_to(PACKAGE)
        Path("dangling").symlink_to("unavailable")
        for dest in (Path("alias/release"), Path("dangling")):
            self.cli("--out", dest, "--json", fail=True)
        Path("linked-details").symlink_to(MANIFEST)
        self.cli("--out", OUT, "--details", "linked-details", "--json", fail=True)
        Path("linked-license").hardlink_to(PACKAGE / "LICENSE")
        self.cli("--out", OUT, "--json", fail=True)
        self.assertFalse(OUT.exists())

    def test_unicode_inputs_and_ascii_console(self):
        args = list(BASE)
        args[args.index("--author") + 1] = "Équipe"
        target = io.TextIOWrapper(io.BytesIO(), encoding="ascii", write_through=True)
        with redirect_stdout(target):
            self.assertEqual(rattle_stack.main([*map(str, args), "--out", "présentation"]), 0)
        data = json.loads((Path("présentation") / RELEASE / "details.json").read_bytes())
        self.assertEqual(data["author"], "Équipe")


if __name__ == "__main__":
    unittest.main()
