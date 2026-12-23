"""Record both reviewed editions of Mothlight Vault and check the generated transition library."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import mkdtemp

from native import run, verify


GAME = Path(__file__).resolve().parents[1] / "init/examples/reward_game"
REPLAY = ["left", "right", "claim", "claim"]


def record(root, edition):
    # These two reviewed scripts are explicitly run by this fixture driver.
    # The model checker itself only receives JSON files.
    raw = run(root, sys.executable, "-B", GAME / "record.py", edition)
    if json.loads(raw) != json.loads((GAME / f"{edition}.json").read_bytes()):
        raise ValueError(f"Review the recorded {edition} table. The game changed.")
    path = root / f"{edition}.json"
    path.write_text(raw, encoding="utf-8")
    script = GAME / ("game.py" if edition == "broken" else "fixed.py")
    turns = "\n".join([*REPLAY, "quit", ""])
    played = subprocess.run([sys.executable, "-B", script], cwd=root, input=turns, text=True,
                            capture_output=True, check=True)
    rewards = played.stdout.count("+1 gold coin!")
    if rewards != (2 if edition == "broken" else 1):
        raise ValueError(f"Unexpected number of rewards in {edition}: {rewards}")
    print(f"Replayed {edition} game  {rewards} reward(s)", flush=True)
    return path


def prepare(root):
    project = root / "reward_game"
    command = ["rattle-stack", "model", GAME / "machine.json", "--out", project, "--json", "--observed"]
    broken = subprocess.run([*command, record(root, "broken")], cwd=root, capture_output=True, text=True)
    report = json.loads(broken.stdout)
    if (broken.returncode != 1 or report["status"] != "failed" or project.exists()
            or len(report["violations"]) != 1 or len(report["mismatches"]) != 1
            or report["violations"][0]["rule"] != "no_double_claim"
            or report["violations"][0]["source"] != "observed"
            or report["violations"][0]["replay"] != REPLAY):
        raise ValueError(report)
    fixed = json.loads(run(root, *command, record(root, "fixed")))
    if (fixed["status"] != "passed" or fixed["checked_pairs"] != 16
            or len(fixed["rules"]) != 4 or fixed["violations"] or fixed["mismatches"]):
        raise ValueError(fixed)
    run(project, "rattle-lock", "--check")
    source = (project / "src/lib.rt").read_text(encoding="utf-8")
    marker = "return (3, 0); } // claimed + claim"
    if source.count(marker) != 1 or source.count("ensures edge_") != 16:
        raise ValueError("Review the generated table before applying the negative control.")
    # Corrupt just the empty-chest implementation in a separate subtarget.
    # Keep every contract and the passing root library intact.
    bad = project / "wrong"
    (bad / "src").mkdir(parents=True)
    shutil.copytree(project / "proofs", bad / "proofs")
    build = (project / "BUILD.bazel").read_text(encoding="utf-8")
    (bad / "BUILD.bazel").write_text(build.replace('name = "reward_game"', 'name = "wrong"'), encoding="utf-8")
    changed = source.replace(marker, marker.replace("(3, 0)", "(3, 1)"))
    (bad / "src/lib.rt").write_text(changed, encoding="utf-8")
    print("Checked 16 recorded transitions and four forbidden outcomes.", flush=True)
    return project


def reject_wrong_reward(project):
    result = subprocess.run(["rattle-check", "--target", "//wrong:wrong", "--json"],
                            cwd=project, text=True, stdout=subprocess.PIPE)
    report = json.loads(result.stdout)
    # Rattle names an early return after its branch, e.g.
    # returns-then-not-second-clause-kept. Require both exact clause names.
    goals = []
    for goal in report["goals"]:
        match = re.fullmatch(r"returns(?:-[a-z0-9_]+)*-clause-([a-z0-9_]+)", goal["name"])
        goals.append((goal["function"], match[1] if match else None))
    expected = {("step", "rule_no_double_claim"), ("step", "edge_3_2")}
    if (result.returncode <= 0 or report["status"] != "failed" or report["target"] != "//wrong:wrong"
            or report["parser"] != "rattle-goals" or report["bazel_exit_code"] != result.returncode
            or report["diagnostic_error"] or report["proof_errors"]
            or len(goals) != len(expected) or set(goals) != expected):
        raise RuntimeError(report)
    print("Deliberately paying twice failed the named rule and exact transition.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--prepare-only", action="store_true", help="check the game and generation without Bazel")
    args = parser.parse_args()
    root = Path(mkdtemp(prefix="rattlestack-machine-")).resolve()
    print(f"Local evidence in {root}", flush=True)
    project = prepare(root)
    if args.prepare_only:
        print("Preparation passed. No native builds ran.")
    else:
        verify(project)
        reject_wrong_reward(project)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Command failed with status {exc.returncode}\n{exc.stdout}\n{exc.stderr}")
