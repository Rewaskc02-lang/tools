"""Test the installed wheel against the public Core archive from one trusted Bazel workspace."""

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
    if (report["target"] != (target or "//:demo") or report["parser"] != "rattle-goals" or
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


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Command failed with status {exc.returncode}\n{exc.stdout}\n{exc.stderr}")
