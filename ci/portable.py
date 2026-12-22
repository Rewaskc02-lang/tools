"""Run the installed, platform-independent Init wheel from outside the source tree."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "init/examples/sample_data/rattle-package.json"


def check(wheel_dir: Path):
    root = Path(tempfile.mkdtemp(prefix="rs-test-"))
    environment = root / "env"
    venv.create(environment, with_pip=True)
    scripts = environment / ("Scripts" if sys.platform == "win32" else "bin")
    suffix = ".exe" if sys.platform == "win32" else ""
    wheel, = wheel_dir.glob("rattle_init-*.whl")
    subprocess.run([scripts / ("python" + suffix), "-m", "pip", "--disable-pip-version-check",
                    "install", "--no-index", "--no-deps", wheel.resolve()], cwd=root, check=True)

    def run(cmd, *args, cwd=root, status=0):
        p = subprocess.run([scripts / (cmd + suffix), *args], text=True, capture_output=True, cwd=cwd)
        if p.returncode != status:
            raise ValueError(f"{cmd} returned {p.returncode}. {p.stdout} {p.stderr}")
        return p.stdout

    # These intentionally include a space and a non-ASCII character.
    dist = root / "café exports"
    catalog = dist / "catalog.json"
    planned = json.loads(run("rattle-pack", MANIFEST, "--dry-run", "--json"))
    run("rattle-pack", MANIFEST, "--out", dist)
    if json.loads(catalog.read_bytes()) != planned:
        raise ValueError("The dry run did not match the actual catalog")
    archive = dist / "sample_data-1.0.0.zip"
    if sha256(archive.read_bytes()).hexdigest() != planned["sha256"]:
        raise ValueError("Published digest does not describe the archive")
    print("Sample ZIP", planned["sha256"], flush=True)
    run("rattle-add", "--catalog", catalog, "--print", "wire", "--json")
    run("rattle-init", "sender", "--catalog", catalog, "--with", "wire", "--vscode")
    moved = root / "other location"
    shutil.copytree(root / "sender", moved)
    result = json.loads(run("rattle-lock", "--catalog", catalog, "--json", cwd=moved))
    if result["direct"] != ["wire"] or result["vendored_files"] != len(planned["files"]):
        raise ValueError(result)
    run("rattle-check", "--dry-run", "--json", cwd=moved)
    src = moved / "vendor/sample_data-1.0.0/codec/wire/src/lib.rt"
    with src.open("ab") as output:
        output.write(b"// deliberate test change\n")
    failure = json.loads(run("rattle-check", "--dry-run", "--json", cwd=moved, status=2))
    if failure["status"] != "setup_error" or "Changed vendored file" not in failure["error"]:
        raise ValueError(failure)
    run("rattle-init", "app", "--with", "binary")
    run("rattle-add", "--project", "app", "linear")
    report = json.loads(run("rattle-lock", "--project", "app", "--json"))
    if report["closure"] != ["binary", "bytes", "linear", "math"]:
        raise ValueError(report)
    print("Verified relocation, vendored drift and dependency selection", sys.platform, sys.version)


if __name__ == "__main__":
    check(Path(sys.argv[1]))
