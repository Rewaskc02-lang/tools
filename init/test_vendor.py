"""Local checks for locked source trees, without Bazel, archives or network access."""

from hashlib import sha256
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import rattle_vendor as vendor


MODULE, VERSION = "sample_data", "1.0.0"
FOLDER = Path("vendor") / f"{MODULE}-{VERSION}"
SOURCES = {
    "MODULE.bazel": b'module(name = "sample_data", version = "1.0.0")\n',
    "LICENSE": b"example license\n",
    "packet/BUILD.bazel": b'rattle_library(name = "packet")\n',
    "packet/src/lib.rt": b"pub fn byte(x: u8) -> u8 { x }\n",
    "packet/proofs/Lib.antt": b"-- automatic tactic\n",
}
LOCK = {name: sha256(data).hexdigest() for name, data in SOURCES.items()}


class VendorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix="rattle-vendor-tests-")))

    def project(self, contents):
        root = Path(tempfile.mkdtemp(dir=self.workspace))
        for name, data in contents.items():
            path = root / FOLDER / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return root

    def test_exact_tree_ignores_sibling_modules_and_project_files(self):
        root = self.project(SOURCES)
        (root / "README.md").write_text("project file")
        (root / "vendor" / "another-1.0.0").mkdir()
        self.assertIsNone(vendor.verify_vendor(root, MODULE, VERSION, LOCK))
        for name, data in SOURCES.items():
            self.assertEqual(vendor.read_member(root / FOLDER, name), data)

    def test_changes_are_detected_even_when_size_is_unchanged(self):
        root = self.project({**SOURCES, "LICENSE": SOURCES["LICENSE"].upper()})
        with self.assertRaisesRegex(ValueError, "Changed.*LICENSE"):
            vendor.verify_vendor(root, MODULE, VERSION, LOCK)

    def test_missing_extra_and_empty_directories(self):
        missing = self.project({k: v for k, v in SOURCES.items() if k != "packet/src/lib.rt"})
        with self.assertRaisesRegex(ValueError, "Missing.*packet/src/lib.rt"):
            vendor.verify_vendor(missing, MODULE, VERSION, LOCK)
        for path in ("packet/src/extra.rt", "packet/.env", "extra"):
            root = self.project(SOURCES)
            extra = root / FOLDER / path
            if path == "extra":
                extra.mkdir()
            else:
                extra.write_bytes(b"untracked")
            with self.assertRaisesRegex(ValueError, "Unexpected"):
                vendor.verify_vendor(root, MODULE, VERSION, LOCK)

    def test_layout_rejects_duplicates_and_conflicts_in_either_order(self):
        self.assertEqual(vendor.source_layout(LOCK), {"packet", "packet/src", "packet/proofs"})
        for pair in (("a.rt", "a.rt"), ("a.rt", "A.rt"), ("src/a.rt", "Src/b.rt"),
                     ("unit.rt", "unit.rt/test.rt"), ("LICENSE", "license/nested/lib.rt")):
            for names in (pair, pair[::-1]):
                with self.subTest(names=names), self.assertRaises(ValueError):
                    vendor.source_layout(names)

    def test_wrong_node_type_on_disk(self):
        first = self.project({"packet": b"file where a directory belongs"})
        second = self.project({"packet/src/lib.rt/other.rt": b"directory where a file belongs"})
        for root in (first, second):
            with self.assertRaises(ValueError):
                vendor.verify_vendor(root, MODULE, VERSION, {"packet/src/lib.rt": LOCK["packet/src/lib.rt"]})

    def test_source_allowlist_applies_at_any_depth(self):
        for prefix in ("", "lib/nested/"):
            for item in ("MODULE.bazel", "BUILD.bazel", "LICENSE", "NOTICE", "types.rt", "Lib.antt"):
                self.assertEqual(vendor.source_name(prefix + item), prefix + item)
            for item in (".env", "BUILD", "src.py", "file.RT", "lib.rt.bak", "secret.txt", "release.zip"):
                with self.assertRaises(ValueError):
                    vendor.source_name(prefix + item)
        for item in ("../lib.rt", "/lib.rt", "a//lib.rt", "a/../b.rt", "a\\b.rt", "a/CON.rt"):
            with self.assertRaises(ValueError):
                vendor.source_name(item)
        # The lock cannot opt an unsupported file into the trusted source set.
        root = self.project({"packet/secret.key": b"private"})
        with self.assertRaises(ValueError):
            vendor.verify_vendor(root, MODULE, VERSION, {"packet/secret.key": sha256(b"private").hexdigest()})

    def test_malformed_lock_is_rejected_before_directory_access(self):
        with patch.object(vendor, "_directory", side_effect=AssertionError):
            for module, version, files in (
                ("bad/path", VERSION, LOCK), (MODULE, "../1.0.0", LOCK), (MODULE, VERSION, {}),
                (MODULE, VERSION, {"LICENSE": "not a digest"}),
                (MODULE, VERSION, {"x.rt": LOCK["LICENSE"], "x.rt/y.rt": LOCK["LICENSE"]}),
            ):
                with self.assertRaises(ValueError):
                    vendor.verify_vendor(self.workspace, module, version, files)

    def test_individual_and_total_size_limits(self):
        root = self.project(SOURCES)
        for limit in ("MEMBER_LIMIT", "SOURCE_LIMIT"):
            with patch.object(vendor, limit, 8), self.assertRaises(ValueError):
                vendor.verify_vendor(root, MODULE, VERSION, LOCK)

    @unittest.skipUnless(os.name == "posix", "POSIX link and FIFO behavior")
    def test_links_at_every_level_are_rejected(self):
        name = "packet/src/lib.rt"
        original = self.project({name: SOURCES[name]})
        for relative in (Path("."), Path("vendor"), FOLDER, FOLDER / "packet", FOLDER / "packet/src",
                         FOLDER / name):
            root = self.project({}) / "project"
            link = root / relative
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(original / relative, target_is_directory=relative != FOLDER / name)
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                vendor.verify_vendor(root, MODULE, VERSION, {name: LOCK[name]})

    @unittest.skipUnless(os.name == "posix", "POSIX link and FIFO behavior")
    def test_hardlink_and_fifo_are_not_source_files(self):
        original = self.project({"LICENSE": SOURCES["LICENSE"]})
        for kind in ("hardlink", "fifo"):
            root = self.project({})
            target = root / FOLDER / "LICENSE"
            target.parent.mkdir(parents=True)
            if kind == "hardlink":
                target.hardlink_to(original / FOLDER / "LICENSE")
            else:
                os.mkfifo(target)
            with self.assertRaises(ValueError):
                vendor.verify_vendor(root, MODULE, VERSION, {"LICENSE": LOCK["LICENSE"]})
            with self.assertRaises(ValueError):
                vendor.read_member(root / FOLDER, "LICENSE")


if __name__ == "__main__":
    unittest.main()
