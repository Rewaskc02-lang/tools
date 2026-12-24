"""Replay the bundled Mothlight Vault game recordings without a network, compiler or model."""

import json
import os
from pathlib import Path

from rattle_machine import Machine
from rattle_setup import _write
from rattle_vendor import _directory


ROOT = Path(__file__).resolve().parent
DATA = ROOT / "rattle_demo_data"
if not DATA.is_dir():
    DATA = ROOT / "examples/reward_game"
FILES = ("README.md", "game.py", "fixed.py", "record.py", "machine.json",
         "proposal.json", "broken.json", "fixed.json")


def register(sub):
    p = sub.add_parser("demo", allow_abbrev=False, description=__doc__,
                       help="catch a double reward in the bundled game")
    p.add_argument("--out", type=Path, action="append", metavar="NEW_DIR",
                   help="copy the example and its recordings into a new directory")
    p.add_argument("--json", action="store_true")


def replay(spec, observed, events):
    table = spec.observations(observed)
    state = spec.initial
    coins = 0
    steps = []
    for event in events:
        edge = table[state, event]
        state = edge["to"]
        coins += int(edge["effect"] == "coin")
        steps.append(dict(event=event, state=state, effect=edge["effect"], wallet=coins))
    return steps


def run(args):
    if args.index:
        raise ValueError("Omit --index. This example reads only the included recordings.")
    if args.out and len(args.out) != 1:
        raise ValueError("Use --out once.")
    # Read only known package resources. In particular, never import game code.
    data = {name: (DATA / name).read_text(encoding="utf-8") for name in FILES}
    model = Machine.parse(json.loads(data["machine.json"]))
    records = {side: json.loads(data[side + ".json"]) for side in ("broken", "fixed")}
    checks = {side: model.check(doc) for side, doc in records.items()}
    failures = checks["broken"]["violations"]
    if (len(failures) != 1 or failures[0]["rule"] != "no_double_claim"
            or failures[0]["source"] != "observed" or checks["fixed"]["status"] != "passed"):
        raise ValueError("Recordings differ from the tested example. Check the installed package.")
    path = failures[0]["replay"]
    games = {side: replay(model, doc, path) for side, doc in records.items()}
    if not path or games["broken"][-1]["wallet"] != 2 or games["fixed"][-1]["wallet"] != 1:
        raise ValueError("The expected double-claim trace did not reproduce.")
    result = dict(schema="rattle-demo/1", status="reproduced", witness=path, checks=checks, replay=games,
                  output=None, scope="Recorded gameplay only. No game code, compiler or AI ran.")
    if args.out:
        dest = args.out[0]
        if not dest.name or dest.name in (".", "..") or os.path.lexists(dest):
            raise ValueError("Choose a new directory for --out.")
        with _directory(dest.parent):
            dest.mkdir(mode=0o700)
            _write(dest, data)
        result["output"] = str(dest)
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        print("Mothlight Vault  |  One chest, one reward\n")
        print("Move        Room          Original    Fixed")
        for step, fixed in zip(games["broken"], games["fixed"]):
            print(f"{step['event']:<12}{step['state']:<14}{step['wallet']:>8}{fixed['wallet']:>9}")
        print("\nThe second claim pays again. The repaired version keeps the wallet at 1.")
        print("Shortest replay   " + " -> ".join(path))
        print(f"Fixed recording   {len(model.table)} transitions match. {len(model.rules)} rules checked.")
        print(result["scope"])
        if args.out:
            print("Inspect the example in " + ascii(str(dest)) + ". Play it with python game.py.")
        else:
            print("Try it locally    rattle-stack demo --out vault")
    return 0
