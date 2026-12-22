"""Read a local catalog through the public CLI without touching a project or network."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import rattle_add


CATALOG = {
    "schema": "rattle-catalog/1",
    "module": "sample_data",
    "version": "1.0.0",
    "url": "https://example.org/releases/v1.0.0/sample_data-1.0.0.zip",
    "sha256": "ab" * 32,
    "strip_prefix": "sample_data-1.0.0",
    "libraries": {
        "wire": {"label": "@sample_data//codec/wire:packet_reader", "crate": "packet_reader",
                 "uses": [], "symbol": "read_u24_be"},
        "text": {"label": "@sample_data//codec/text:packet_text", "crate": "packet_text",
                 "uses": ["wire"], "symbol": "read_text"},
        # Deliberately shadow Core's bytes key and exercise a two-hop dependency.
        "bytes": {"label": "@sample_data//raw:sample_bytes", "crate": "sample_bytes",
                  "uses": ["text"], "symbol": "read_sample"},
    },
}
LOCAL = ("--catalog", "sample data.json")


class CatalogCliTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="rattle-catalog-cli-")))
        self.enterContext(contextlib.chdir(root))
        Path(LOCAL[1]).write_text(json.dumps(CATALOG), encoding="utf-8")
        Path("MODULE.bazel").write_text('module(name = "consumer")\n\nbazel_dep(name = "rattle")\n')
        Path("BUILD.bazel").write_text('''load("@rattle//bazel:rules.bzl", "rattle_library")

rattle_library(
    name = "consumer",
    visibility = ["//visibility:public"],
)
''')
        Path("src").mkdir()
        Path("src/lib.rt").write_text("// local work\n")
        for api in ("socket.getaddrinfo", "socket.socket.connect", "urllib.request.urlopen",
                    "subprocess.Popen", "os.system"):
            blocked = self.enterContext(patch(api, side_effect=AssertionError(api)))
            self.addCleanup(blocked.assert_not_called)

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in Path(".").rglob("*")}

    def invoke(self, *args, expect=0):
        before = self.snapshot()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = rattle_add.main(list(args))
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(self.snapshot(), before, args)
        self.assertEqual(code, expect, err.getvalue() or out.getvalue())
        if expect:
            self.assertTrue(err.getvalue() or out.getvalue())
        return out.getvalue()

    def test_list_reports_only_the_specified_catalog(self):
        text = self.invoke(*LOCAL, "--list")
        report = json.loads(self.invoke(*LOCAL, "--list", "--json"))
        for field in ("module", "version", "sha256"):
            self.assertEqual(report[field], CATALOG[field])
        entries = {t["library"]: (t["label"], t["uses"]) for t in report["targets"]}
        self.assertEqual(entries, {k: (v["label"], v["uses"])
                                   for k, v in CATALOG["libraries"].items()})
        for key in entries:
            self.assertIn(key, text)

    def test_print_is_deterministic_and_deduplicated(self):
        text = self.invoke(*LOCAL, "--print", "wire", "text", "wire")
        self.assertEqual(text, self.invoke(*LOCAL, "--print", "text", "wire"))
        self.assertEqual(text.count("archive_override("), 1)
        for key in ("wire", "text"):
            entry = CATALOG["libraries"][key]
            self.assertEqual(text.count(entry["label"]), 1)
            self.assertEqual(text.count(f'use {entry["crate"]}::{entry["symbol"]};'), 1)
        self.assertNotIn(CATALOG["libraries"]["bytes"]["label"], text)

    def test_print_json_distinguishes_direct_labels_from_transitive_dependencies(self):
        output = self.invoke(*LOCAL, "--print", "bytes", "bytes", "--json")
        self.assertEqual(output, self.invoke(*LOCAL, "--print", "bytes", "--json"))
        report = json.loads(output)
        self.assertEqual(report["deps"], ["@sample_data//raw:sample_bytes"])
        self.assertEqual(report["imports"], ["use sample_bytes::read_sample;"])
        self.assertEqual(report["closure"], ["bytes", "text", "wire"])
        module = report["module_bazel"]
        self.assertEqual(module.count("archive_override("), 1)
        for field in ("module", "url", "sha256", "strip_prefix"):
            self.assertIn(CATALOG[field], module)

    def test_shadowing_is_local_and_never_falls_back_to_core(self):
        bundled = self.invoke("--list", "--json")
        self.assertEqual(json.loads(bundled)["module"], "rattlestack_core")
        text = self.invoke(*LOCAL, "--print", "bytes")
        self.assertIn("@sample_data//raw:sample_bytes", text)
        self.assertNotIn("rattlestack_core", text)
        self.assertNotIn("@sample_data//codec/", text)
        self.invoke(*LOCAL, "--print", "wire", "math", expect=2)
        self.invoke("--print", "wire", expect=2)
        self.assertEqual(self.invoke("--list", "--json"), bundled)
        self.assertIn("@rattlestack_core//bytes:stack_bytes", self.invoke("--print", "bytes"))
        state = json.loads(self.invoke("--check", "--json"))
        self.assertEqual(state["target"], "//:consumer")
        self.assertFalse(state["configured"])
        self.assertIsNone(state["pin"])

    def test_catalog_cannot_select_project_or_mutate_it(self):
        for args in ((), ("bytes",), ("--check",), ("--check", "--json"),
                     ("--dry-run", "bytes"), ("--project", ".", "--print", "bytes"),
                     ("--list", "--project=."), ("--print",), ("--list", "bytes"),
                     ("--print", "--list"), ("--print", "unknown", "--json")):
            with self.subTest(args=args):
                self.invoke(*LOCAL, *args, expect=2)

    def test_missing_catalog_does_not_fall_back_to_a_bundled_name(self):
        self.invoke("--catalog", "missing.json", "--print", "bytes", expect=2)


if __name__ == "__main__":
    unittest.main()
