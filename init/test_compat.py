"""Keep reviewed historical Core releases usable across bundled catalog upgrades."""

from contextlib import chdir, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import rattle_add as add
from rattle_catalog import parse_catalog
import rattle_check as check
import rattle_init as init
import rattle_lock as lock


def legacy():
    # The five exports published with Core 0.1.0, independent of the current wheel.
    libs = {}
    for key in ("binary", "bytes", "linear", "math", "spans"):
        uses = {"binary": ["bytes"], "linear": ["math"]}.get(key, [])
        libs[key] = {"label": f"@rattlestack_core//{key}:stack_{key}", "crate": f"stack_{key}",
                     "uses": uses}
    return {
        "schema": "rattlestack-core/1", "module": "rattlestack_core", "version": "0.1.0",
        "url": "https://github.com/rattle-stack/core/releases/download/v0.1.0/rattlestack-core-0.1.0.zip",
        "sha256": "322c1cbb7606de90dec6f8cd5158f713c3e6b6c4832065e3f16f61c2567eb514",
        "strip_prefix": "rattlestack-core-0.1.0", "libraries": libs,
    }


class CompatibilityTests(unittest.TestCase):
    def test_core_020_keeps_all_six_historical_exports_and_its_own_hash(self):
        data = legacy()
        data.update(version="0.2.0", url=data["url"].replace("0.1.0", "0.2.0"),
                    strip_prefix="rattlestack-core-0.2.0",
                    sha256="6046e01d4efeeabf5bd38f8178f42a146f124529d7e615aabcec6f14aa5064d1")
        data["libraries"]["ascii"] = {"crate": "stack_ascii",
            "label": "@rattlestack_core//ascii:stack_ascii", "uses": []}
        self.assertEqual(parse_catalog(data).closure(["ascii", "binary"]), ["ascii", "binary", "bytes"])
        with self.assertRaisesRegex(ValueError, "Core pin"):
            parse_catalog(dict(data, sha256="0" * 64))
        data["libraries"]["binary"]["uses"] = []
        with self.assertRaisesRegex(ValueError, "dependency graph"):
            parse_catalog(data)

    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        for api in ("socket.getaddrinfo", "socket.socket.connect", "subprocess.Popen"):
            self.enterContext(patch(api, side_effect=AssertionError(api)))
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.object(init, "CORE_VERSION", "9.9.9"))
        self.enterContext(patch.object(add, "CORE_VERSION", "9.9.9"))
        self.enterContext(patch.object(init, "CORE_SHA256", "ab" * 32))
        self.enterContext(patch.object(init, "CORE_URL", legacy()["url"].replace("0.1.0", "9.9.9")))
        self.enterContext(patch.dict(init.LIBRARIES, {
            "ascii": init.Library("Test export", "use stack_ascii::decimal_digit;", ""),
            "new_reader": init.Library("Test dependency", "use stack_new_reader::decode;", "", ("ascii",)),
        }))
        Path("old.json").write_text(json.dumps(legacy()))

    def test_read_only_check_preserves_single_core_reporting_for_historical_clients(self):
        self.assertEqual(init.main(["old", "--catalog", "old.json", "--with", "binary"]), 0)
        root = Path("old")
        original = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(add.main(["--project", "old", "--check", "--json"]), 0)
        result = json.loads(out.getvalue())
        self.assertEqual(result["target"], "//:old")
        self.assertTrue(result["configured"])
        pin = result["pin"]
        for key in ("module", "version", "sha256", "url"):
            self.assertEqual(pin[key], legacy()[key])
        self.assertEqual(pin["schema"], "rattle-add/1")
        self.assertEqual(pin["targets"], [{"library": "binary", "label": init.label("binary"),
                                          "uses": ["bytes"], "imports": "use stack_binary::read_u16_be;"}])
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(add.main(["--project", "old", "--check"]), 0)
        self.assertIn("Core pin matches 0.1.0", out.getvalue())
        self.assertEqual(original, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()})
        self.assertEqual(add.main(["--project", "old", "ascii"]), 2)

    def test_old_project_can_add_from_the_same_release_but_never_loses_its_pin(self):
        self.assertEqual(init.main(["old", "--catalog", "old.json", "--with", "binary"]), 0)
        root = Path("old")
        pin = (root / "MODULE.bazel").read_bytes()
        original = (root / "rattle.lock").read_bytes()
        self.assertEqual(lock.check_project(root, Path("old.json"))["closure"], ["binary", "bytes"])
        with chdir(root):
            self.assertEqual(check.main(["--dry-run"]), 0)
            self.assertEqual(add.main(["--apply", "ascii"]), 2)
            self.assertEqual(Path("rattle.lock").read_bytes(), original)
            self.assertEqual(add.main(["--project", ".", "--catalog", "../old.json", "--apply", "linear"]), 0)
        self.assertEqual((root / "MODULE.bazel").read_bytes(), pin)
        result = lock.check_project(root)
        self.assertEqual(result["version"], "0.1.0")
        self.assertEqual(result["closure"], ["binary", "bytes", "linear", "math"])

    def test_legacy_pin_and_edges_stay_bound_to_the_reviewed_release(self):
        extra = dict(legacy()["libraries"], ascii={"label": "@rattlestack_core//ascii:stack_ascii",
                                                  "crate": "stack_ascii", "uses": []})
        for change in ({"sha256": "11" * 32}, {"strip_prefix": "other"},
                       {"url": "https://example.org/core-0.1.0.zip"}, {"libraries": extra}):
            with self.subTest(field=next(iter(change))), self.assertRaisesRegex(ValueError, "Core pin"):
                parse_catalog({**legacy(), **change})
        self.assertEqual(init.main(["old", "--catalog", "old.json", "--with", "binary"]), 0)
        with chdir("old"):
            path = Path("rattle.lock")
            raw = path.read_bytes()
            for change in ("hide", "redirect"):
                data = json.loads(raw)
                libs = data["package"]["libraries"]
                if change == "hide":
                    libs.pop("bytes")
                    libs["binary"]["uses"] = []
                else:
                    libs["bytes"]["label"] = "@rattlestack_core//other:stack_bytes"
                path.write_text(json.dumps(data))
                with self.assertRaisesRegex(ValueError, "Core pin"):
                    lock.check_project(Path("."))
                self.assertEqual(check.main([]), 2)
                self.assertEqual(add.main(["--check", "--json"]), 2)

    def test_new_crates_only_conflict_when_reachable(self):
        self.assertEqual(init.main(["stack_ascii"]), 0)
        root = Path("stack_ascii")
        original = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
        for key in ("ascii", "new_reader"):
            for mode in ([], ["--dry-run"], ["--apply"], ["--dry-run", "--json"]):
                self.assertEqual(add.main(["--project", str(root), *mode, key]), 2)
                self.assertEqual(original, {p: p.read_bytes() for p in root.rglob("*") if p.is_file()})
        self.assertEqual(add.main(["--project", str(root), "binary"]), 0)
        self.assertEqual(lock.check_project(root)["closure"], ["binary", "bytes"])
        self.assertEqual(init.main(["ascii"]), 0)
        self.assertEqual(add.main(["--project", "ascii", "ascii"]), 0)
        self.assertEqual(lock.check_project(Path("ascii"))["direct"], ["ascii"])


if __name__ == "__main__":
    unittest.main()
