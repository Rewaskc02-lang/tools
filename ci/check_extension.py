"""Check the exact VSIX payload and its offline VS Code entrypoint."""
import json
from pathlib import Path
import stat
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1] / "vscode"
RUNTIME = {"src/extension.js", "src/language.js", "src/scan.js"}
FILES = RUNTIME | {"NOTICE", "LICENSE", "README.md", "rattlestack.png"}
for language in ("rattle", "antt"):
    FILES.update({f"snippets/{language}.json", f"syntaxes/{language}.tmLanguage.json",
                  f"{language}-language-configuration.json"})
RENAMED = {"LICENSE": "LICENSE.txt", "README.md": "readme.md"}
COPIED = {"extension/" + RENAMED.get(name, name): name for name in FILES}
METADATA = {"[Content_Types].xml", "extension.vsixmanifest", "extension/package.json"}


def require(value, message):
    if not value:
        raise ValueError(message)


def check_archive(archive):
    """Validate a built archive without extracting or executing it."""
    names = archive.namelist()
    require(len(names) == len(set(names)), "Duplicate VSIX path")
    require(set(names) == COPIED.keys() | METADATA, "Unexpected or missing VSIX file")
    require(not any(stat.S_ISLNK(entry.external_attr >> 16) for entry in archive.infolist()),
            "Unexpected VSIX symlink")
    require(archive.testzip() is None, "Invalid VSIX checksum")
    for name, path in COPIED.items():
        require(archive.read(name) == (ROOT / path).read_bytes(), f"Different bytes in {name}")

    source = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
    require(json.loads(archive.read("extension/package.json")) == source, "Packaged manifest differs")
    require(set(source["files"]) == FILES, "Review changes to the package allowlist")
    require(source["main"] == "./src/extension.js", "Unexpected runtime entrypoint")
    require(not {"browser", "activationEvents", "dependencies", "optionalDependencies",
                 "extensionDependencies", "extensionPack"}.intersection(source),
            "Unexpected dependencies or explicit activation")
    require(set(source["contributes"]) == {"configuration", "languages", "grammars",
                                          "snippets", "problemMatchers"},
            "Review new extension contributions")
    identity = ElementTree.fromstring(archive.read("extension.vsixmanifest")).find(".//{*}Identity")
    require(identity is not None and all(
        identity.get(key) == source[field] for key, field in
        (("Id", "name"), ("Publisher", "publisher"), ("Version", "version"))
    ), "VSIX identity differs from package.json")
    return source


if __name__ == "__main__":
    with ZipFile(sys.argv[1]) as vsix:
        package = check_archive(vsix)
        print(package["name"], package["version"], "verified")
