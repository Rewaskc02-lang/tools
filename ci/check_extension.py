"""Check that the VSIX contains only the reviewed declarative extension."""
import json
from pathlib import Path
import sys
from zipfile import ZipFile

root = Path(__file__).resolve().parents[1] / "vscode"
copied = ["NOTICE", "rattlestack.png"]
for lang in ("rattle", "antt"):
    copied.extend([f"snippets/{lang}.json", f"syntaxes/{lang}.tmLanguage.json",
                   f"{lang}-language-configuration.json"])
expected = {"extension/" + path: path for path in copied}
expected["extension/LICENSE.txt"] = "LICENSE"
metadata = {"[Content_Types].xml", "extension.vsixmanifest", "extension/package.json",
            "extension/readme.md"}
with ZipFile(sys.argv[1]) as archive:
    assert archive.testzip() is None
    assert set(archive.namelist()) == set(expected) | metadata
    assert len(archive.namelist()) == len(expected) + len(metadata)
    for name, path in expected.items():
        assert archive.read(name) == (root / path).read_bytes(), name
    packaged = json.loads(archive.read("extension/package.json"))
    source = json.loads((root / "package.json").read_text())
    for key in ("name", "version", "publisher", "contributes", "engines"):
        assert packaged[key] == source[key], key
    assert not any(k in packaged for k in ("main", "browser", "activationEvents", "dependencies"))
    print(packaged["name"], packaged["version"], "verified")
