"""Mothlight Vault with an empty-chest guard."""

from game import play, step as original_step


def step(state, event):
    if state == "claimed" and event == "claim":
        return "claimed", "none"
    return original_step(state, event)


if __name__ == "__main__":
    play(step)
