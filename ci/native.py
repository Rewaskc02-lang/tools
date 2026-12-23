"""Test installed wheels against Core and a separate trusted package fixture."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import mkdtemp


def run(folder, *args):
    return subprocess.run(args, cwd=folder, text=True, capture_output=True, check=True).stdout


def graph(folder, expected):
    output = run(folder, "bazel", "--ignore_all_rc_files", "query", "--noimplicit_deps",
                 "--override_module=rattle=" + str(Path(os.environ["RATTLE_HOME"]) / "rattle"),
                 "deps(//:demo)")
    found = set(re.findall(r"//[a-z_]+:stack_([a-z_]+)$", output, re.M))
    if found != expected:
        raise ValueError(f"Dependency closure mismatch. Found {found}, expected {expected}.")
    print("Checked Core closure", sorted(found), flush=True)


def verify(folder, target=None, expected=None, *, locked=False):
    args = ["rattle-check", "--json"]
    if locked:
        args.append("--locked")
    if target is not None:
        args.extend(["--target", target])
    result = subprocess.run(args, cwd=folder, text=True, stdout=subprocess.PIPE)
    report = json.loads(result.stdout)
    if (report["target"] != (target or f"//:{folder.name}") or report["parser"] != "rattle-goals" or
            report["diagnostic_error"] or report["proof_errors"] or
            report["bazel_exit_code"] != result.returncode):
        raise RuntimeError(report)
    goals = [(g["function"], g["name"]) for g in report["goals"]]
    if expected is None:
        valid = report["status"] == "passed" and result.returncode == 0 and not goals
    else:
        valid = report["status"] == "failed" and result.returncode != 0 and goals == [expected]
    if not valid:
        raise RuntimeError(report)
    if locked and "--lockfile_mode=error" not in report["command"]:
        raise RuntimeError("Strict Bazel lock enforcement was absent")
    print("Checked", report["target"], "with goals", goals, "locked" if locked else "", flush=True)


def locked_build(project):
    locks = [project / name for name in ("rattle.lock", "MODULE.bazel.lock")]
    before = [path.read_bytes() for path in locks]
    verify(project, locked=True)
    if [path.read_bytes() for path in locks] != before:
        raise RuntimeError("A locked build changed dependency state")
    print("Strict build preserved both locks", project.name, flush=True)


FRAME_SIZE = """
#[total]
pub fn frame_size(high: u8, middle: u8, low: u8) -> u32
    ensures size { result ≡ high * 65536 + middle * 256 + low + 3 }
{
    read_u24_be(high, middle, low) + 3
}
"""


def mixed(root):
    """Use both readers in a single, relocated project and inspect the real Bazel graph."""
    manifest = Path(__file__).resolve().parents[1] / "init/examples/sample_data/rattle-package.json"
    dist = root / "mixed release"
    run(root, "rattle-pack", manifest, "--out", dist)
    run(root, "rattle-init", "receiver", "--with", "binary")
    app = root / "receiver"
    names = ("src/lib.rt", "proofs/Lib.antt", "MODULE.bazel", "BUILD.bazel", "rattle.lock")
    before = {name: (app / name).read_bytes() for name in names}
    command = ("rattle-add", "--project", app, "--catalog", dist / "catalog.json", "wire", "--json")
    plan = json.loads(run(root, *command, "--dry-run"))
    if plan["status"] != "dry_run" or any((app / n).read_bytes() != before[n] for n in names):
        raise ValueError("The mixed-package preview changed the project")
    applied = json.loads(run(root, *command, "--apply"))
    if (applied != dict(plan, status="applied") or
            any((app / n).read_bytes() != before[n] for n in names[:2]) or
            not (app / "MODULE.bazel").read_bytes().startswith(before["MODULE.bazel"])):
        raise ValueError("Adding wire changed the existing client or pin")
    source = app / "src/lib.rt"
    source.write_text(plan["imports"][0] + "\n" + source.read_text(encoding="utf-8") + FRAME_SIZE,
                      encoding="utf-8")
    clone = root / "relocated" / app.name
    shutil.copytree(app, clone)
    dist.rename(root / "archived mixed release")
    report = json.loads(run(clone, "rattle-lock", "--check", "--json"))
    if (report["direct"] != ["rattlestack_core:binary", "sample_data:wire"] or
            report["closure"] != ["rattlestack_core:binary", "rattlestack_core:bytes", "sample_data:wire"]
            or report["vendored_files"] != 9):
        raise ValueError(report)
    output = run(clone, "bazel", "--ignore_all_rc_files", "query", "--noimplicit_deps",
                 "--override_module=rattle=" + str(Path(os.environ["RATTLE_HOME"]) / "rattle"),
                 "deps(//:receiver)")
    core = set(re.findall(r"//[a-z_]+:stack_([a-z_]+)$", output, re.M))
    exports = set(re.findall(r"//codec/[a-z_]+:([a-z_]+)$", output, re.M))
    if core != {"binary", "bytes"} or exports != {"packet_reader"}:
        raise ValueError(f"Unexpected mixed client graph. Core {core}, sample {exports}")
    print("Verified the mixed graph includes only binary, bytes and wire", flush=True)
    verify(clone)
    locked_build(clone)


def external(root):
    """Exercise the public commands with an independently versioned module."""
    manifest = Path(__file__).resolve().parents[1] / "init/examples/sample_data/rattle-package.json"
    dist = root / "local release"
    release = os.environ.get("RATTLE_SAMPLE_RELEASE")
    args = ["rattle-pack", manifest, "--out", dist]
    if release:
        if not re.fullmatch(r"rattle-init-v[0-9]+\.[0-9]+\.[0-9]+", release):
            raise ValueError("Invalid example release tag")
        base = f"https://github.com/rattle-stack/tools/releases/download/{release}/"
        args.extend(["--url", base + "sample_data-1.0.0.zip"])
    run(root, *args)
    catalog = dist / "catalog.json"
    if release:
        # Only use published metadata that is identical to a fresh package
        # of the reviewed fixture. Bazel then checks the remote ZIP digest.
        remote = run(root, "curl", "--fail", "--silent", "--show-error", "--location",
                     "--retry", "3", "--max-time", "45", base + "catalog.json")
        if remote != catalog.read_text(encoding="utf-8"):
            raise ValueError("Published catalog differs from the reviewed sample")
        print("Verified published catalog", release, flush=True)
    else:
        print("Checking local ZIP and catalog", flush=True)
    module = None
    for key, name, crate, other, caller in (
        ("wire", "sender", "packet_reader", "text_reader", FRAME_SIZE),
        ("text", "decimal", "text_reader", "packet_reader", """
#[total]
pub fn digit(byte: u8) -> (u8, bool)
    requires { 48 ≤ byte × byte < 58 }
    ensures accepted { result.1 ≡ true }
    ensures value { result.0 + 48 ≡ byte }
{
    read_digit(byte)
}
"""),
    ):
        plan = json.loads(run(root, "rattle-add", "--catalog", catalog, "--print", key, "--json"))
        label = f"@sample_data//codec/{key}:{crate}"
        if plan["deps"] != [label] or plan["closure"] != [key] or len(plan["imports"]) != 1:
            raise ValueError(f"Incorrect plan for {key}")
        run(root, "rattle-init", name, "--catalog", catalog, "--with", key)
        project = root / name
        pin = (project / "MODULE.bazel").read_text()
        build = (project / "BUILD.bazel").read_text()
        locked = json.loads(run(project, "rattle-lock", "--check", "--catalog", catalog, "--json"))
        if (locked["direct"] != [key] or locked["closure"] != [key] or
                locked["sha256"] != plan["sha256"] or build.count(label) != 1 or other in build):
            raise ValueError(f"Project does not implement the preview for {key}")
        if release:
            if pin.count(plan["module_bazel"]) != 1 or locked["vendored_files"]:
                raise ValueError("Expected the reviewed remote archive override")
        elif "local_path_override(" not in pin or locked["vendored_files"] != 9 or "file://" in pin:
            raise ValueError("Local packages must be portable verified sources")
        # Build the first project as generated. Place the second consumer under
        # the same root to reuse the cold Rattle proof build.
        if module is None:
            module = project
            target = f"//:{name}"
        else:
            dest = module / name
            dest.mkdir()
            shutil.copyfile(project / "BUILD.bazel", dest / "BUILD.bazel")
            shutil.copytree(project / "proofs", dest / "proofs")
            (dest / "src").mkdir()
            project, target = dest, f"//{name}:{name}"
        source = project / "src/lib.rt"
        source.write_text(plan["imports"][0] + "\n" + caller, encoding="utf-8")
        output = run(module, "bazel", "--ignore_all_rc_files", "query", "--noimplicit_deps",
                     "--override_module=rattle=" + str(Path(os.environ["RATTLE_HOME"]) / "rattle"),
                     f"deps({target})")
        exports = set(re.findall(r"//codec/[a-z_]+:([a-z_]+)$", output, re.M))
        if exports != {crate} or ":stack_" in output:
            raise ValueError(f"Unexpected dependencies for {target}: {exports}")
        print("Checked external dependency", label, "without", other, flush=True)
        verify(module, None if module == project else target)
        if module == project:
            locked_build(project)

    # A real external call still needs to meet the client's own contract.
    source = module / "src/lib.rt"
    text = source.read_text()
    if text.count("read_u24_be(high, middle, low) + 3") != 1:
        raise ValueError("Review the negative frame length example")
    source.write_text(text.replace("read_u24_be(high, middle, low) + 3", "read_u24_be(high, middle, low)"))
    verify(module, expected=("frame_size", "returns-clause-size"))


def main():
    root = Path(mkdtemp(prefix="rattlestack-consumer-"))
    run(root, "rattle-init", "demo", "--vscode")
    app = root / "demo"
    graph(app, set())
    verify(app)
    source = (app / "src/lib.rt").read_bytes()
    run(app, "rattle-add", "binary")
    graph(app, {"binary", "bytes"})

    # Adding the first target must yield the same build as a fresh starter.
    starter = root / "starter"
    starter.mkdir()
    run(starter, "rattle-init", "demo", "--with", "binary", "--vscode")
    for name in ("MODULE.bazel", "BUILD.bazel", "rattle.lock"):
        if (app / name).read_bytes() != (starter / "demo" / name).read_bytes():
            raise RuntimeError(f"The first rattle-add produced a different {name}")
    verify(app)
    run(app, "rattle-add", "linear")
    run(app, "rattle-add", "--check")
    graph(app, {"binary", "bytes", "linear", "math"})
    if (app / "src/lib.rt").read_bytes() != source:
        raise RuntimeError("rattle-add modified source")
    verify(app)
    locked_build(app)

    # Build the generated starters and negative controls as subpackages of the
    # same module so the proof cache is shared.
    for name, libs in (
        ("packet", ("binary",)),
        ("vectors", ("linear",)),
        ("digits", ("ascii",)),
        ("combined", ("ascii", "binary", "linear", "spans", "bytes", "math")),
        ("identity_wrong", ()),
        ("broken", ("bytes",)),
    ):
        run(root, "rattle-init", name, *[x for lib in libs for x in ("--with", lib)])
        sub = app / name
        sub.mkdir()
        for item in ("src", "proofs"):
            shutil.copytree(root / name / item, sub / item)
        shutil.copyfile(root / name / "BUILD.bazel", sub / "BUILD.bazel")
        expected = None
        if name == "identity_wrong":
            path = sub / "src/lib.rt"
            src = path.read_text()
            if src.count("\n    value\n") != 1:
                raise ValueError("The identity template changed. Review the negative control.")
            path.write_text(src.replace("\n    value\n", "\n    0\n"))
            expected = ("identity", "returns-clause-preserved")
        if name == "broken":
            path = sub / "src/lib.rt"
            src = path.read_text()
            if src.count("read_be(high, low)") != 1:
                raise ValueError("The wire template changed. Review the negative control.")
            path.write_text(src.replace("read_be(high, low)", "read_be(low, high)"))
            expected = ("port", "returns-clause-wire")
        verify(app, f"//{name}:{name}", expected)
    external(root)
    mixed(root)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Command failed with status {exc.returncode}\n{exc.stdout}\n{exc.stderr}")
