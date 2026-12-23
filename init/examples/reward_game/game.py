"""Mothlight Vault, a tiny terminal game with an intentional double-claim bug."""

MACHINE_NAME = "reward_game"
STATES = ("trail", "bridge", "vault", "claimed")
EVENTS = ("left", "right", "claim", "restart")
INITIAL = "trail"

SCENES = {
    "trail": "A moth circles the left arch. Two tunnels lead into the hill.",
    "bridge": "A lantern flickers across the bridge, on your right.",
    "vault": "An open chest holds one gold coin. Type claim to take it.",
    "claimed": "The chest is empty. Type restart for a fresh expedition.",
}


def step(state, event):
    """Take one turn. The wallet is a display counter and never affects a turn."""
    if state not in STATES or event not in EVENTS:
        raise ValueError("Unknown room or command.")
    if event == "restart":
        return INITIAL, "none"
    if event == "claim":
        # Bug: the empty chest still pays out.
        if state in ("vault", "claimed"):
            return "claimed", "coin"
        return state, "none"
    if state == "trail":
        return ("bridge" if event == "left" else "trail"), "none"
    if state == "bridge":
        return ("vault" if event == "right" else "trail"), "none"
    return state, "none"


def play(transition):
    print(" *  MOTHLIGHT VAULT  *\nFind the chest, then claim its coin.")
    state, coins = INITIAL, 0
    while True:
        print(f"\n[{state.upper()}]   Wallet {coins}\n{SCENES[state]}")
        try:
            event = input("left / right / claim / restart / quit > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if event == "quit":
            return
        if event not in EVENTS:
            print("Choose one of the listed commands.")
            continue
        state, effect = transition(state, event)
        if effect == "coin":
            coins += 1
            print("+1 gold coin!")
        elif event == "claim":
            print("Nothing to collect.")


if __name__ == "__main__":
    play(step)
