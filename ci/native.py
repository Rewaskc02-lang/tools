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


def verify(folder, target=None, expected=None):
    args = ["rattle-check", "--json"]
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
    print("Checked", report["target"], "with goals", goals, flush=True)


def external(root):
    """Exercise the public commands with an independently versioned module."""
    manifest = Path(__file__).resolve().parents[1] / "init/examples/sample_data/rattle-package.json"
    dist = root / "local release"
    run(root, "rattle-pack", manifest, "--out", dist)
    catalog = dist / "catalog.json"
    module = None
    for key, name, crate, other, caller in (
        ("wire", "sender", "packet_reader", "text_reader", """
#[total]
pub fn frame_size(high: u8, middle: u8, low: u8) -> u32
    ensures size { result ≡ high * 65536 + middle * 256 + low + 3 }
{
    read_u24_be(high, middle, low) + 3
}
"""),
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
        if pin.count(plan["module_bazel"]) != 1 or build.count(label) != 1 or other in build:
            raise ValueError(f"Project does not implement the preview for {key}")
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
    for name in ("MODULE.bazel", "BUILD.bazel"):
        if (app / name).read_bytes() != (starter / "demo" / name).read_bytes():
            raise RuntimeError(f"The first rattle-add produced a different {name}")
    verify(app)
    run(app, "rattle-add", "linear")
    run(app, "rattle-add", "--check")
    graph(app, {"binary", "bytes", "linear", "math"})
    if (app / "src/lib.rt").read_bytes() != source:
        raise RuntimeError("rattle-add modified source")
    verify(app)

    # Build the generated starters and negative controls as subpackages of the
    # same module so the proof cache is shared.
    for name, libs in (
        ("packet", ("binary",)),
        ("vectors", ("linear",)),
        ("combined", ("binary", "linear", "spans", "bytes", "math")),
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


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Command failed with status {exc.returncode}\n{exc.stdout}\n{exc.stderr}")
