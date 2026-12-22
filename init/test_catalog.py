"""Catalog and generated-project invariants, independent of Bazel and network access."""

import contextlib
from hashlib import sha256
from io import BytesIO, StringIO, TextIOWrapper
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

import rattle_add
from rattle_catalog import parse_catalog, read_json
import rattle_check
import rattle_init
import rattle_pack


SAMPLE = Path(__file__).resolve().parent / "examples/sample_data/rattle-package.json"
ARCHIVE = "sample_data-1.0.0.zip"
HTTPS = "https://example.org/releases/v1.0.0/" + ARCHIVE


def example():
    manifest = json.loads(SAMPLE.read_text())
    manifest.pop("files")
    return dict(manifest, schema="rattle-catalog/1", strip_prefix="sample_data-1.0.0",
                sha256="af" * 32, url=HTTPS)


class CatalogChecks(unittest.TestCase):
    def test_malformed_fields(self):
        catalog = example()
        for field in catalog:
            with self.subTest(missing=field), self.assertRaises(ValueError):
                parse_catalog({k: v for k, v in catalog.items() if k != field})
        for field, values in {
            "schema": [None, "rattle-catalog/2", "rattlestack-core/1"],
            "module": ["Rattle", "bazel_tools", "sample\n", "a:", "rattle", "rattlestack_core"],
            "version": ["1", "1.0", "1.0.0\n", "01.0.0", "0.2.0", True],
            "sha256": [None, "af" * 31, "FF" * 32, "g" * 64],
            "strip_prefix": ["", ".", "..", "/absolute", "a/../b", "a\\b", '"foo"'],
            "files": [[], {"a": "zzz"}, {"X.rt": "1" * 64, "x.rt": "2" * 64}],
            "libraries": [{}, ["a"], {"foo": None}],
            "extra": [True],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    parse_catalog({**catalog, field: value})

    def test_no_paths_or_urls_outside_the_source_policy(self):
        catalog = example()
        for path in ("../wrapper.rt", "pkg//x", "/tmp/escape", "x/../x", "x\\a.rt", "a/%2e%2e",
                     "C:/Temp", "a/NUL.rt", "a/con", "a/./lib", ".git/HEAD", "a/hidden.", "a\nb"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                parse_catalog(dict(catalog, files={path: "0"*64}))
        for url in ("../" + ARCHIVE, "./export/" + ARCHIVE, "./../" + ARCHIVE, "file:///tmp/" + ARCHIVE,
                    "https://example.org/latest.zip", "https://example.org/releases/v1.0.01/file.zip",
                    HTTPS.replace("https:", "http:"), HTTPS.replace("://", "://alice@"),
                    HTTPS + "#other", HTTPS + "?q=v1.0.0", HTTPS.replace("org/", "org/../"),
                    HTTPS.replace("org/", "org/%2e%2e/"), "https://example.org/1.0.0/foo\n.zip",
                    'https://example.org/1.0.0/evil").zip', 123):
            with self.subTest(url=url), self.assertRaises(ValueError):
                parse_catalog(dict(catalog, url=url))

    def test_invalid_targets_and_names(self):
        for field, values in {
            "label": ["@unknown//codec/wire:packet_reader", "//codec/wire:packet_reader",
                      "@sample_data//codec/wire", "@sample_data//codec/wire:wrong",
                      "@sample_data//codec/../wire:packet_reader", "@sample_data//...:packet_reader",
                      '@sample_data//:packet_reader")', "@sample_data//codec:packet_reader:more"],
            "crate": ["self", "fn", "text_reader", "text", "foo.bar", False],
            "symbol": ["fn", "read;", "alias as bad", "a\nb", "", None],
            "uses": ["text", ["text","text"], ["unknown"], [{}]],
            "unexpected": ["field"],
        }.items():
            for value in values:
                doc = example()
                doc["libraries"]["wire"][field] = value
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    parse_catalog(doc)
        for crate in ("fn", "text_reader", "text"):
            doc = example()
            doc["libraries"]["wire"].update(crate=crate, label="@sample_data//wire:" + crate)
            with self.assertRaises(ValueError):
                parse_catalog(doc)

    def test_transitive_uses_and_cycles(self):
        doc = example()
        libs = doc["libraries"]
        libs["common"] = dict(crate="shared", label="@sample_data//:shared", uses=[])
        libs["both"] = dict(crate="decoder", label="@sample_data//codec:decoder", uses=["wire", "text"])
        libs["wire"]["uses"] = libs["text"]["uses"] = ["common"]
        spec = parse_catalog(doc)
        plan = spec.select(Path("sample.json"), ("both","both"))
        self.assertEqual(plan.closure, ("both","common","text","wire"))
        self.assertEqual(plan.deps, ("@sample_data//codec:decoder",))
        self.assertEqual(plan.imports, ())
        for cycle in ("common", "both"):
            libs["common"]["uses"] = [cycle]
            with self.assertRaisesRegex(ValueError, "cycle"):
                parse_catalog(doc)

    def test_colliding_symbols_keep_both_dependencies(self):
        doc = example()
        for target in doc["libraries"].values():
            target["symbol"] = "decode"
        plan = parse_catalog(doc).select(Path("unused"), ["wire", "text"])
        self.assertEqual(len(plan.deps), 2)
        self.assertEqual(plan.imports, ())
        self.assertEqual(plan.qualified, ("text_reader::decode","packet_reader::decode"))
        doc["libraries"]["text"]["symbol"] = "identity"
        plan = parse_catalog(doc).select(Path("unused"), ["text"])
        self.assertEqual(plan.qualified, ("text_reader::identity",))

    def test_reserved_module_names_never_generate_unusable_locks(self):
        for module in ("con", "aux", "com1", "prn", "nul", "lpt9"):
            doc = dict(example(), module=module)
            for row in doc["libraries"].values():
                row["label"] = row["label"].replace("sample_data", module)
            with self.assertRaisesRegex(ValueError, "Reserved module"):
                parse_catalog(doc)

    def test_dotted_or_hyphenated_module_and_root_label(self):
        doc = example()
        doc.update(module="demo.tools-lib", libraries={
            "text": dict(crate="ascii", label="@demo.tools-lib//:ascii", uses=[])
        })
        self.assertEqual(parse_catalog(doc).closure(["text"]), ["text"])


class ClientChecks(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(contextlib.chdir(folder))
        self.path = Path("catalog.json")
        self.path.write_text(json.dumps(example()))
        self.args = ["--catalog", str(self.path), "--with", "wire"]

    def invoke(self, fn, *args, status=0):
        out, err = StringIO(), StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                result = fn(list(args))
            except SystemExit as e:
                result = e.code
        self.assertEqual(status, result, err.getvalue() or out.getvalue())
        return out.getvalue()

    def test_duplicate_invalid_and_oversize_json(self):
        for data in (b'{"a": {"wire":1, "wire":2}}', b'{"a":1, "\\u0061":2}', b'[]', b'\xff',
                     b'['*3000 + b']'*3000, b' ' * 1_048_576 + b'{}'):
            self.path.write_bytes(data)
            with self.assertRaises(ValueError):
                read_json(self.path)

    def test_new_project_matches_the_immutable_print_plan(self):
        with patch("socket.socket.connect", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError):
            preview = self.invoke(rattle_init.main, "observer", *self.args, "--dry-run")
            self.assertIn("sample_data 1.0.0", preview)
            self.assertFalse(Path("observer").exists())
            plan = json.loads(self.invoke(rattle_add.main, "--catalog", str(self.path),
                                         "--print", "wire", "--json"))
            self.assertFalse(plan["sha256_checked"])
            self.invoke(rattle_init.main, "observer", *self.args, "--vscode")
            self.invoke(rattle_init.main, "observer", *self.args, status=2)
            with contextlib.chdir("observer"):
                module = Path("MODULE.bazel").read_text()
                build = Path("BUILD.bazel").read_text()
                self.assertIn(plan["module_bazel"], module)
                self.assertIn(plan["deps"][0], build)
                self.assertNotIn("text_reader", build)
                self.assertNotIn("rattlestack_core", build + module)
                self.assertIn(plan["imports"][0], Path("README.md").read_text())
                self.assertIn("identity", Path("src/lib.rt").read_text())
                report = json.loads(self.invoke(rattle_check.main, "--dry-run", "--json"))
                self.assertEqual(report["target"], "//:observer")
                self.invoke(rattle_add.main, "binary", status=2)
                self.assertEqual(Path("MODULE.bazel").read_text(), module)
                self.assertEqual(Path("BUILD.bazel").read_text(), build)

    def test_no_partial_projects(self):
        arg = ["--catalog", str(self.path)]
        for options in (["observer", *arg], ["observer", *self.args, *arg], ["sample_data", *self.args],
                        ["packet_reader", *self.args], ["observer", *arg, "--with", "bytes"]):
            self.invoke(rattle_init.main, *options, status=2)
            self.assertEqual(list(Path(".").iterdir()), [self.path])
        self.assertIn("text_reader", self.invoke(rattle_init.main, *arg, "--list"))

    def test_local_archive_pin_is_checked_without_extracting_it(self):
        dist = Path("dir with spaces #1")
        self.invoke(rattle_pack.main, str(SAMPLE), "--out", str(dist))
        path = dist / self.path
        preview = ["--catalog", str(path), "--print", "wire", "--json"]
        result = json.loads(self.invoke(rattle_add.main, *preview))
        self.assertTrue(result["sha256_checked"])
        self.assertIn((dist / ARCHIVE).resolve().as_uri(), result["module_bazel"])
        self.assertEqual(sorted(p.name for p in dist.iterdir()), [self.path.name, ARCHIVE])
        # Corrupt the copy inside this disposable fixture.
        with (dist / ARCHIVE).open("ab") as out:
            out.write(b"unexpected trailer")
        error = self.invoke(rattle_add.main, *preview, status=2)
        self.assertIn("SHA-256", json.loads(error)["error"])
        self.invoke(rattle_init.main, "observer", "--catalog", str(path), "--with", "wire", status=2)
        self.assertFalse(Path("observer").exists())

    def test_local_archive_must_be_safe_even_if_the_outer_digest_matches(self):
        for name in ("../other.rt", "pkg/../other.rt", "pkg/bad\\path.rt", "other/file.rt",
                     "pkg/file.rt", "pkg/alias.rt", "pkg/missing.rt"):
            with self.subTest(name=name):
                data = BytesIO()
                with ZipFile(data, "w") as archive:
                    archive.writestr("pkg/MODULE.bazel", b"content")
                    entry = ZipInfo(name)
                    if name.endswith("alias.rt"):
                        entry.create_system = 3
                        entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                    archive.writestr(entry, b"content")
                config = dict(example(), url="./"+ARCHIVE, sha256=sha256(data.getvalue()).hexdigest(),
                              strip_prefix="pkg")
                if name.endswith(("file.rt","missing.rt")):
                    config["files"] = {"MODULE.bazel": sha256(b"content").hexdigest(),
                                       "file.rt":"b"*64}
                Path(ARCHIVE).write_bytes(data.getvalue())
                with self.assertRaises(ValueError):
                    parse_catalog(config).override(self.path)
        self.assertFalse(Path("other.rt").exists())

    @unittest.skipUnless(os.name == "posix", "POSIX special files")
    def test_reject_linked_or_special_catalog_and_zip(self):
        for name in ("input", "link"):
            p = Path(name)
            if name == "input":
                os.mkfifo(p)
            else:
                p.symlink_to(self.path)
            with self.assertRaises(ValueError):
                read_json(p)
        Path(ARCHIVE).symlink_to(self.path)
        with self.assertRaises(ValueError):
            parse_catalog(dict(example(), url="./"+ARCHIVE)).override(self.path)

    def test_local_catalog_must_match_the_real_module_and_export_paths(self):
        self.invoke(rattle_pack.main, str(SAMPLE), "--out", "out")
        path = Path("out/catalog.json")
        original = json.loads(path.read_text())
        bad = json.loads(path.read_text())
        bad["libraries"]["wire"]["label"] = "@sample_data//codec/typo:packet_reader"
        with self.assertRaisesRegex(ValueError, "Missing required"):
            parse_catalog(bad).override(path)
        bad = dict(original, version="1.0.1", url="./sample_data-1.0.1.zip")
        shutil.copyfile(Path("out") / ARCHIVE, Path("out/sample_data-1.0.1.zip"))
        with self.assertRaisesRegex(ValueError, "literal version"):
            parse_catalog(bad).override(path)
        with ZipFile(Path("out") / ARCHIVE, "a") as z:
            z.writestr(original["strip_prefix"] + "/LICENSE/", b"")
        original["sha256"] = sha256((Path("out") / ARCHIVE).read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "directory"):
            parse_catalog(original).override(path)

    def test_author_identity_and_ascii_console(self):
        shutil.copytree(SAMPLE.parent, "example")
        for module in ('module(name = "someone_else", version = "1.0.0")',
                       'module(name = "sample_data", version = "1.2.3")',
                       'module(name = "sample_data")', 'module(name = get_name(), version = "1.0.0")'):
            Path("example/MODULE.bazel").write_text(module)
            self.invoke(rattle_pack.main, "example/rattle-package.json", "--out", "artifacts", status=2)
            self.assertFalse(Path("artifacts").exists())
        Path("example/MODULE.bazel").write_text(
            "# Header\nmodule(\n  version = '1.0.0',\n  name = 'sample_data',\n)\n")
        sink = TextIOWrapper(BytesIO(), encoding="ascii", write_through=True)
        with contextlib.redirect_stdout(sink):
            self.assertEqual(rattle_pack.main(["example/rattle-package.json", "--out", "café"]), 0)
        self.assertTrue((Path("café")/ARCHIVE).is_file())


if __name__ == "__main__":
    unittest.main()
