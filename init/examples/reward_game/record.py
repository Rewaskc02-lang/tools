"""Run only the two reviewed example implementations, independently of machine.json."""

import argparse
import json

if __package__:
    from . import fixed, game
else:
    import fixed
    import game


def record(step):
    rows = []
    for state in game.STATES:
        for event in game.EVENTS:
            target, effect = step(state, event)
            rows.append({"from": state, "event": event, "to": target, "effect": effect})
    return {"schema": "rattle-observed/1", "name": game.MACHINE_NAME, "initial": game.INITIAL,
            "transitions": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("edition", choices=("broken", "fixed"))
    args = parser.parse_args()
    transition = game.step if args.edition == "broken" else fixed.step
    print(json.dumps(record(transition), indent=2))
