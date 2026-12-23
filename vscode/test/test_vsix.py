"""Exercise the release checker with in-memory VSIX fixtures."""
from io import BytesIO
import json
from pathlib import Path
import stat
import sys
import unittest
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ci"))
from check_extension import COPIED, ROOT, check_archive


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        self.contents = {key: (ROOT / file).read_bytes() for key, file in COPIED.items()}
        self.contents.update({
            "extension/package.json": json.dumps(self.manifest).encode(),
            "[Content_Types].xml": b"<Types/>",
            "extension.vsixmanifest": (
                '<PackageManifest><Metadata><Identity Id="rattle-antt" Publisher="rattle-stack" '
                f'Version="{self.manifest["version"]}" /></Metadata></PackageManifest>'
            ).encode(),
        })

    def validate(self, symlink=None):
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            for name, value in self.contents.items():
                info = ZipInfo(name)
                if name == symlink:
                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(info, value)
        with ZipFile(data) as archive:
            return check_archive(archive)

    def test_reviewed_payload(self):
        self.assertEqual(self.validate(), self.manifest)
        self.assertIn("extension/src/extension.js", self.contents)

    def test_untested_runtime(self):
        self.contents["extension/src/extension.js"] += b"\n// changed"
        with self.assertRaisesRegex(ValueError, "Different bytes"):
            self.validate()

    def test_extraneous_file(self):
        self.contents["extension/notes.txt"] = b"unlisted"
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            self.validate()

    def test_changed_manifest(self):
        self.contents["extension/package.json"] = json.dumps(
            {**self.manifest, "main": "./different.js"}).encode()
        with self.assertRaisesRegex(ValueError, "manifest differs"):
            self.validate()

    def test_wrong_publisher(self):
        self.contents["extension.vsixmanifest"] = self.contents["extension.vsixmanifest"].replace(
            b"rattle-stack", b"someone-else")
        with self.assertRaisesRegex(ValueError, "identity"):
            self.validate()

    def test_symlink(self):
        with self.assertRaisesRegex(ValueError, "symlink"):
            self.validate("extension/src/scan.js")


if __name__ == "__main__":
    unittest.main()
