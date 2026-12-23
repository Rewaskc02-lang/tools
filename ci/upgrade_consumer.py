"""Preview two local reserve releases, then check one caller against both on Linux."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import mkdtemp

from native import run, verify


TOOLS = Path(__file__).resolve().parents[1]
MODULE = "reservation_api"
LABEL = "@reservation_api//:slots"
EXACT = """use slots::reserve;

#[total]
pub fn reserve_pair() -> u8
    ensures exact { result ≡ 6 }
{
    reserve(4, 2)
}
"""
# The new guarantee permits 7. Preserve the caller's exact promise by
# capping its result, using the library's lower bound in the other branch.
REPAIRED = EXACT.replace("    reserve(4, 2)", """    let count = reserve(4, 2);
    if count > 6 { 6 } else { count }""")


def snapshot(root):
    """Include empty directories and detect writes even if the final bytes match."""
    return {p.relative_to(root): (p.lstat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in root.rglob("*")}


def check_pin(project, catalog):
    info = json.loads(catalog.read_bytes())
    result = json.loads(run(project, "rattle-lock", "--check", "--catalog", catalog, "--json"))
    if (result["module"] != MODULE or result["version"] != info["version"]
            or result["sha256"] != info["sha256"] or result["direct"] != ["reserve"]
            or result["vendored_files"] != len(info["files"]) or not result["catalog_compared"]):
        raise ValueError(f"Unexpected local pin for {catalog}: {result}")


def release(root, side, version):
    """Package the reviewed source verbatim, then generate a real vendored consumer."""
    folder = root / side
    src = folder / "library"
    (src / "src").mkdir(parents=True)
    (src / "proofs").mkdir()
    shutil.copyfile(TOOLS / f"contracts/examples/{side}.rt", src / "src/lib.rt")
    shutil.copyfile(TOOLS / "init/examples/sample_data/codec/wire/proofs/Lib.antt", src / "proofs/Lib.antt")
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(TOOLS / "init" / name, src / name)
    (src / "MODULE.bazel").write_text(
        f'module(name = "{MODULE}", version = "{version}")\n\nbazel_dep(name = "rattle")\n',
        encoding="utf-8", newline="")
    (src / "BUILD.bazel").write_text('''load("@rattle//bazel:rules.bzl", "rattle_library")

rattle_library(
    name = "slots",
    visibility = ["//visibility:public"],
)
''', encoding="utf-8", newline="")
    manifest = {
        "schema": "rattle-package/1", "module": MODULE, "version": version,
        "libraries": {"reserve": {"crate": "slots", "label": LABEL, "symbol": "reserve", "uses": []}},
        "files": ["BUILD.bazel", "LICENSE", "MODULE.bazel", "NOTICE", "proofs/Lib.antt", "src/lib.rt"],
    }
    path = src / "rattle-package.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    run(folder, "rattle-pack", path, "--out", "release")
    catalog = folder / "release/catalog.json"
    info = json.loads(catalog.read_bytes())
    source_digest = sha256((src / "src/lib.rt").read_bytes()).hexdigest()
    if info["version"] != version or info["files"]["src/lib.rt"] != source_digest:
        raise ValueError(f"Packed source differs from {side}.rt")
    run(folder, "rattle-init", "caller", "--catalog", catalog, "--with", "reserve")
    project = folder / "caller"
    (project / "src/lib.rt").write_bytes(EXACT.encode())
    check_pin(project, catalog)
    print(f"Checked {MODULE}@{version}  SHA-256 {info['sha256']}", flush=True)
    return catalog, project


def prepare(root):
    previous, original = release(root, "before", "1.0.0")
    candidate, revised = release(root, "after", "2.0.0")
    for name in ("BUILD.bazel", "src/lib.rt", "proofs/Lib.antt"):
        if (original / name).read_bytes() != (revised / name).read_bytes():
            raise ValueError(f"The two callers must have identical {name}")
    repaired = revised / "repaired"
    (repaired / "src").mkdir(parents=True)
    shutil.copytree(revised / "proofs", repaired / "proofs")
    (repaired / "src/lib.rt").write_bytes(REPAIRED.encode())
    build = (revised / "BUILD.bazel").read_bytes()
    if build.count(b'name = "caller"') != 1 or build.count(LABEL.encode()) != 1:
        raise ValueError("Review the generated caller rule.")
    (repaired / "BUILD.bazel").write_bytes(build.replace(b'name = "caller"', b'name = "repaired"'))

    before = snapshot(root)
    output = run(original, "rattle-stack", "preview", previous, candidate, "--project", ".", "--json")
    if snapshot(root) != before:
        raise RuntimeError("The preview modified an input or consumer.")
    report = json.loads(output)
    if report["module"] != MODULE or report["status"] != "ok":
        raise ValueError("Expected a successful comparison of the packaged module.")
    for side, path in (("before", previous), ("after", candidate)):
        info = json.loads(path.read_bytes())
        if any(report[side][key] != info[key] for key in ("version", "sha256")):
            raise ValueError(f"Preview does not describe the {side} release.")
    edits = report["functions"]["changes"]
    if {"name": "reserve", "line": 7} not in report["caller"]["mentions"]:
        raise ValueError("Missing reference to the reviewed call in src/lib.rt")
    if (len(edits) != 1 or edits[0]["name"] != "reserve" or edits[0]["kind"] != "modified"
            or edits[0]["fields"] != ["requires", "ensures"]):
        raise ValueError(f"Expected changed requirements and guarantees for reserve, got {edits}")
    (root / "preview.json").write_text(output, encoding="utf-8", newline="")
    print("Preview found changed requires and ensures for reserve. Both projects stayed unchanged.", flush=True)
    return original, revised, previous, candidate


def switch(workspace, action, catalog):
    command = ["rattle-stack", action, "--catalog", catalog, "--json"]
    dry = json.loads(run(workspace, *command, "--dry-run"))
    expected = dict(dry, status="applied")
    result = json.loads(run(workspace, *command, "--expect-plan", dry["plan_sha256"], "--apply"))
    if result != expected:
        raise ValueError(f"{action} differs from its plan")
    check_pin(workspace, catalog)


def exercise(root, original, revised, previous, candidate):
    # Reuse the cold proof cache at one absolute workspace path. Both generated
    # clients and both releases remain available separately for inspection.
    workspace = root / "caller"
    shutil.copytree(original, workspace)
    print("1.0.0  Prove the caller returns exactly 6.", flush=True)
    verify(workspace)
    switch(workspace, "upgrade", candidate)
    if (workspace / "src/lib.rt").read_bytes() != EXACT.encode():
        raise RuntimeError("The caller changed during the release switch.")
    print("2.0.0  The same call is allowed, but its guarantee also permits 7.", flush=True)
    verify(workspace, expected=("reserve_pair", "returns-clause-exact"))
    shutil.copytree(revised / "repaired", workspace / "repaired")
    print("2.0.0  Cap the result and prove the original exact guarantee again.", flush=True)
    verify(workspace, target="//repaired:repaired")
    switch(workspace, "rollback", previous)
    for name in ("rattle.lock", "MODULE.bazel", "BUILD.bazel", "src/lib.rt", "proofs/Lib.antt"):
        if (workspace / name).read_bytes() != (original / name).read_bytes():
            raise RuntimeError(f"Rollback changed {name}")
    verify(workspace)
    print("Verified the original caller after rolling back the dependency.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--prepare-only", action="store_true", help="check both packages and the preview without Bazel")
    args = parser.parse_args()
    root = Path(mkdtemp(prefix="rattlestack-upgrade-")).resolve()
    print(f"Local releases, callers and preview report in {root}", flush=True)
    projects = prepare(root)
    if args.prepare_only:
        print("Preparation passed. No native builds ran.")
    else:
        exercise(root, *projects)
        print("Verified the original caller, expected proof failure and repaired caller.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Command failed with status {exc.returncode}\n{exc.stdout}\n{exc.stderr}")
