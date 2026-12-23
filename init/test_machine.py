"""Finite-table checking and generation must be deterministic, offline and non-executing."""

from contextlib import chdir, redirect_stderr, redirect_stdout
import io
from itertools import product
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import rattle_check
import rattle_lock
import rattle_machine as machine
import rattle_stack


EXAMPLE = Path(__file__).resolve().parent / "examples/reward_game"
MODEL = EXAMPLE / "machine.json"
BROKEN = EXAMPLE / "broken.json"
FIXED = EXAMPLE / "fixed.json"
REPLAY = ["left", "right", "claim", "claim"]


def read(path=MODEL):
    return json.loads(path.read_bytes())


def row(doc, state, event):
    return next(r for r in doc["transitions"] if (r["from"], r["event"]) == (state, event))


def snapshot(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in root.rglob("*")}


class MachineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(self.root))
        for api in ("socket.getaddrinfo", "socket.socket.connect", "urllib.request.urlopen",
                    "subprocess.Popen", "os.system", "rattle_stack.fetch", "rattle_stack.read_index"):
            blocked = self.enterContext(patch(api, side_effect=AssertionError(api)))
            self.addCleanup(blocked.assert_not_called)

    def cli(self, *args, status=0, text=False):
        out, err = io.StringIO(), io.StringIO()
        command = ["model", *map(str, args)]
        if not text:
            command.append("--json")
        with redirect_stdout(out), redirect_stderr(err):
            code = rattle_stack.main(command)
        self.assertEqual(code, status, err.getvalue() or out.getvalue())
        if text:
            return err.getvalue() if code == 2 else out.getvalue()
        self.assertEqual(err.getvalue(), "")
        result = json.loads(out.getvalue())
        self.assertEqual(result["schema"], "rattle-model-check/1")
        self.assertEqual(result["status"], ("passed", "failed", "error")[code])
        if code == 2:
            self.assertTrue(result["error"])
        return result

    def save(self, doc, filename="input.json"):
        path = Path(filename)
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    def test_model_only_reports_scope_and_performs_no_project_operations(self):
        Path("rattle.lock").write_bytes(b"unrelated")
        Path("game.py").write_text('raise AssertionError("must never import application code")')
        path = self.save(read())
        before = snapshot(self.root)
        result = self.cli(path)
        self.assertFalse(result["observed"])
        self.assertEqual(result["checked_pairs"], 16)
        self.assertEqual(len(result["rules"]), 4)
        self.assertEqual(result["violations"], [])
        self.assertEqual(result["mismatches"], [])
        self.assertIsNone(result["project"])
        self.assertIn("Model only", self.cli(path, text=True))
        self.assertIn("No application code", result["scope"])
        self.assertEqual(before, snapshot(self.root))

    def test_double_reward_has_a_replay_and_no_output(self):
        args = (MODEL, "--observed", BROKEN, "--out", "proof")
        before = snapshot(EXAMPLE)
        report = self.cli(*args, status=1)
        failure, = report["violations"]
        mismatch, = report["mismatches"]
        self.assertTrue(report["observed"])
        self.assertEqual(failure, {
            "source": "observed", "rule": "no_double_claim", "replay": REPLAY, "replay_from": "trail",
            "transition": {"from": "claimed", "event": "claim", "to": "claimed", "effect": "coin"},
        })
        self.assertEqual(mismatch["expected"], {"to": "claimed", "effect": "none"})
        self.assertEqual(mismatch["observed"], {"to": "claimed", "effect": "coin"})
        self.assertEqual(mismatch["replay"], REPLAY)
        self.assertIn("left -> right -> claim -> claim", self.cli(*args, text=True, status=1))
        self.assertIsNone(report["project"])
        self.assertFalse(Path("proof").exists())
        self.assertEqual(before, snapshot(EXAMPLE))

    def test_hand_authored_proposal_matches_the_recording_domain_and_citations(self):
        proposal = read(EXAMPLE / "proposal.json")
        code = (EXAMPLE / "game.py").read_text(encoding="utf-8").splitlines()
        self.assertIn("hand-authored", proposal["assumptions"][0])
        self.assertIn('MACHINE_NAME = "reward_game"', code)
        intended = {
            "no_double_claim": 'if state in ("vault", "claimed"):',
            "no_coin_on_trail": 'return state, "none"',
            "no_coin_on_bridge": 'return state, "none"',
            "close_after_reward": 'return "claimed", "coin"',
        }
        for entry in proposal["evidence"]:
            self.assertEqual(entry["file"], "game.py")
            quoted = code[entry["line"] - 1].strip()
            self.assertEqual(quoted, intended[entry["rule"]])
        args = ["explore", str(EXAMPLE), "--file", "game.py", "--goal", "A chest pays once until restart.",
                "--proposal", str(EXAMPLE / "proposal.json"), "--out", "review", "--json"]
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(rattle_stack.main(args), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "needs_review")
        self.assertIsNone(result["agent"])
        model = Path("review/machine.json")
        self.assertEqual(read(model), read())
        self.assertEqual(self.cli(model, "--observed", BROKEN, status=1)["violations"][0]["replay"], REPLAY)
        self.assertEqual(self.cli(model, "--observed", FIXED)["mismatches"], [])
        self.assertEqual(rattle_lock.check_project(Path("review/rattle"))["project"], "reward_game")

    def test_model_and_recording_violations_remain_distinct(self):
        spec = read()
        row(spec, "claimed", "claim")["effect"] = "coin"
        path = self.save(spec)
        report = self.cli(path, "--observed", BROKEN, "--out", "no", status=1)
        self.assertEqual([v["source"] for v in report["violations"]], ["model", "observed"])
        self.assertEqual(report["mismatches"], [])
        self.assertFalse(Path("no").exists())
        only_model = self.cli(path, status=1)
        self.assertEqual(only_model["violations"], report["violations"][:1])

    def test_mismatch_without_rule_violation_still_fails(self):
        actual = read(FIXED)
        row(actual, "trail", "right")["to"] = "bridge"
        report = self.cli(MODEL, "--observed", self.save(actual), status=1)
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["mismatches"][0]["replay"], ["right"])
        self.assertEqual(report["mismatches"][0]["observed"]["to"], "bridge")

    def test_disconnected_recording_never_invents_a_path(self):
        actual = read(BROKEN)
        row(actual, "bridge", "right")["to"] = "trail"
        report = self.cli(MODEL, "--observed", self.save(actual), "--out", "proof", status=1)
        self.assertFalse(Path("proof").exists())
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["unreachable_observed"], ["vault", "claimed"])
        self.assertIn("no_double_claim", report["untested_observed_rules"])
        first, isolated = report["mismatches"]
        self.assertEqual(first["replay"], ["left", "right"])
        self.assertEqual((isolated["replay_from"], isolated["replay"]), ("claimed", ["claim"]))

    def test_replay_uses_the_observed_path_and_deterministic_event_order(self):
        actual = read(BROKEN)
        row(actual, "trail", "right")["to"] = "vault"
        actual["transitions"].reverse()
        report = self.cli(MODEL, "--observed", self.save(actual), status=1)
        self.assertEqual(report["violations"][0]["replay"], ["right", "claim", "claim"])
        self.assertEqual(report["mismatches"][1]["replay"], ["right", "claim", "claim"])
        row(actual, "trail", "right")["to"] = "bridge"
        report = self.cli(MODEL, "--observed", self.save(actual), status=1)
        self.assertEqual(report["violations"][0]["replay"], REPLAY)

    def test_rule_conjunction_and_shortest_violation_first(self):
        spec = read()
        spec["forbid"] = [
            {"name": "later", "from": "vault", "event": "claim", "to": "claimed", "effect": "coin"},
            {"name": "earlier", "from": "trail", "event": "left", "to": "bridge"},
            {"name": "both_required", "from": "vault", "event": "claim", "to": "claimed", "effect": "none"},
        ]
        violations = self.cli(self.save(spec), status=1)["violations"]
        self.assertEqual([(v["rule"], v["replay"]) for v in violations],
                         [("earlier", ["left"]), ("later", ["left", "right", "claim"])])

    def test_every_two_state_two_event_two_effect_table(self):
        # Small independent oracle. B is reachable iff either outgoing edge from A goes there.
        states, events, effects = ["a", "b"], ["z", "y"], ["off", "on"]
        for outcomes in product(list(product(states, effects)), repeat=4):
            rows = [dict({"from": s}, event=e, to=t, effect=f)
                    for (s, e), (t, f) in zip(product(states, events), outcomes)]
            data = dict(schema=machine.MODEL, name="small", initial="a", states=states, events=events,
                        effects=effects, transitions=list(reversed(rows)),
                        forbid=[{"name": "guard", "from": "b", "event": "z", "effect": "on"}])
            possible = [r["event"] for r in rows[:2] if r["to"] == "b"]
            if not possible:
                with self.assertRaisesRegex(ValueError, "Unreachable"):
                    machine.Machine.parse(data)
                continue
            checked = machine.Machine.parse(data).check()
            replay = [v["replay"] for v in checked["violations"]]
            self.assertEqual(replay, [[possible[0], "z"]] if rows[2]["effect"] == "on" else [])

    def test_valid_project_has_exact_contracts_and_preserves_input(self):
        path = self.save(read())
        before = path.read_bytes()
        root = Path("proof folder")
        result = self.cli(path, "--observed", FIXED, "--out", root)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(result["project"], str(root))
        self.assertTrue(result["observed"])
        self.assertEqual(result["mismatches"], [])
        self.assertEqual(result["violations"], [])
        self.assertEqual(rattle_lock.check_project(root)["direct"], [])
        self.assertEqual(read(root / "machine.json"), read())
        source = (root / "src/lib.rt").read_text(encoding="utf-8")
        self.assertIn("pub fn step(state: u8, event: u8) -> (u8, u8)", source)
        self.assertIn("requires state_id { state < 4 }", source)
        self.assertIn("ensures rule_no_double_claim { state ≡ 3 → event ≡ 2 → result.1 ≡ 1 → ⊥ }", source)
        self.assertIn("state ≡ 2 → event ≡ 2 → result.0 ≡ 2 → result.1 ≡ 1 → ⊥", source)
        self.assertEqual(source.count("ensures rule_"), 4)
        self.assertEqual(source.count("ensures edge_"), 16)
        for item in read()["transitions"]:
            s, e = result["states"].index(item["from"]), result["events"].index(item["event"])
            t, f = result["states"].index(item["to"]), result["effects"].index(item["effect"])
            self.assertIn(f"ensures edge_{s}_{e} {{ state ≡ {s} → event ≡ {e} → "
                          f"result.0 ≡ {t} × result.1 ≡ {f} }}", source)
            line, = [line for line in source.splitlines() if line.endswith(f"// {item['from']} + {item['event']}")]
            self.assertIn(f"({t}, {f})", line)
        self.assertIn("state 0", (root / "README.md").read_text(encoding="utf-8"))
        with chdir(root), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(rattle_check.main(["--dry-run", "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["target"], "//:reward_game")

    def test_generation_is_repeatable_and_independent_of_row_order(self):
        doc = read()
        doc["transitions"].reverse()
        self.cli(MODEL, "--out", "first")
        self.cli(self.save(doc), "--out", "other")
        def files(name):
            return {p: data for p, (_, data) in snapshot(Path(name)).items()}

        self.assertEqual(files("first"), files("other"))
        for raw in files("other").values():
            if raw is not None:
                self.assertNotIn(str(self.root).encode(), raw)

    def test_one_state_one_event_and_nonzero_initial(self):
        doc = dict(schema=machine.MODEL, name="stay", initial="idle", states=["idle"],
                   events=["press"], effects=["none", "coin"],
                   transitions=[{"from": "idle", "event": "press", "to": "idle", "effect": "none"}],
                   forbid=[{"name": "never_pay", "from": "idle", "event": "press", "effect": "coin"}])
        self.cli(self.save(doc), "--out", "single")
        self.assertIn("    (0, 0) // idle + press", Path("single/src/lib.rt").read_text(encoding="utf-8"))
        doc = read()
        doc["states"].reverse()
        self.cli(self.save(doc), "--out", "reordered")
        self.assertIn("state 3", Path("reordered/README.md").read_text(encoding="utf-8"))
        self.assertEqual(self.cli(self.save(doc), "--observed", BROKEN, status=1)["violations"][0]["replay"], REPLAY)

    def test_maximum_pairs_and_rules_keep_identifiers_separate_from_numeric_expressions(self):
        states = [f"state_{n}" for n in range(16)]
        events = ["open", "close", "advance", "restart"]
        effects = [f"outcome_{n}" for n in range(32)]
        rows = [{"from": state, "event": event, "to": states[(i + 1) % 16], "effect": effects[0]}
                for i, state in enumerate(states) for event in events]
        rules = [{"name": f"guard_{n}", "from": row["from"], "event": row["event"], "effect": effects[31]}
                 for n, row in enumerate(rows[:32])]
        data = dict(schema=machine.MODEL, name="full", initial=states[0], states=states, events=events,
                    effects=effects, transitions=rows, forbid=rules)
        result = self.cli(self.save(data), "--out", "large")
        self.assertEqual(result["checked_pairs"], 64)
        source = Path("large/src/lib.rt").read_text(encoding="utf-8")
        self.assertEqual(source.count("ensures edge_"), 64)
        self.assertEqual(source.count("ensures rule_"), 32)
        self.assertIn("ensures effect_id { result.1 < 32 }", source)
        self.assertIn("result.1 ≡ 31 → ⊥", source)
        self.assertNotIn("outcome_", source.split("pub fn step")[1])

    def test_wrong_state_after_claim_breaks_the_table_even_when_no_rule_fires(self):
        actual = read(FIXED)
        row(actual, "claimed", "left")["to"] = "vault"
        result = self.cli(MODEL, "--observed", self.save(actual), status=1)
        self.assertFalse(result["violations"])
        self.assertEqual(result["mismatches"][0]["replay"], ["left", "right", "claim", "left"])

    def test_rejects_bad_schema_names_limits_and_unused_states(self):
        for field, values in {
            "schema": ["rattle-machine/2", None],
            "name": ["fn", "con", "../outside", "quote\"", "a" * 33, "bad\nname", 3],
            "initial": [None, "missing", ["trail"]],
            "states": [[], ["a"] * 2, [f"s{i}" for i in range(17)], ["bad;name"], [1]],
            "events": ["start", [None], [f"e{i}" for i in range(17)]],
            "effects": [[], ["none", "none"], ["x" * 33], [f"e{i}" for i in range(33)]],
            "transitions": [{}, [], [None], read()["transitions"] * 5],
            "forbid": [[], None, [None], read()["forbid"] * 9],
            "execute": ["never"],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.cli(self.save({**read(), field: value}), "--out", "invalid", status=2)
        doc = read()
        doc["states"] = [f"s{i}" for i in range(16)]
        doc["events"] = [f"e{i}" for i in range(5)]
        self.assertIn("64", self.cli(self.save(doc), status=2)["error"])
        doc = read()
        row(doc, "bridge", "right")["to"] = "trail"
        self.assertIn("Unreachable", self.cli(self.save(doc), status=2)["error"])
        self.assertFalse(Path("invalid").exists())

    def test_bad_tables_and_rules_never_silently_pass(self):
        for key in ("from", "event", "to", "effect"):
            for bad in ("unknown", 3, [], None):
                for original in (MODEL, FIXED):
                    doc = read(original)
                    doc["transitions"][0][key] = bad
                    flags = (MODEL, "--observed") if original == FIXED else ()
                    self.cli(*flags, self.save(doc), status=2)
        for edit in ("duplicate", "conflict", "extra", "missing", "incomplete"):
            for original in (MODEL, FIXED):
                doc = read(original)
                rows = doc["transitions"]
                if edit == "duplicate":
                    rows.append(rows[0])
                elif edit == "conflict":
                    rows.append(dict(rows[0], to="claimed"))
                elif edit == "extra":
                    rows[0]["action"] = "unexpected"
                elif edit == "missing":
                    rows.pop()
                else:
                    rows[0].pop("to")
                flags = (MODEL, "--observed") if original == FIXED else ()
                self.cli(*flags, self.save(doc), status=2)
        known = read()["forbid"][0]
        for change in (dict(known, effect="bad"), dict(known, to="unknown"), dict(known, event="missing"),
                       dict(known, name="bad } label"), dict(known, additional="field"),
                       {k: v for k, v in known.items() if k != "effect"}):
            self.cli(self.save(dict(read(), forbid=[change])), status=2)
        for change in (dict(known, name="another"), dict(known, event="restart")):
            self.cli(self.save(dict(read(), forbid=[known, change])), status=2)

    def test_invalid_observed_identity_and_duplicate_arguments(self):
        for change in ({"schema": machine.MODEL}, {"name": "another"}, {"initial": "bridge"}, {"extra": "x"}):
            self.cli(MODEL, "--observed", self.save({**read(FIXED), **change}), status=2)
        self.cli(MODEL, "--observed", FIXED, "--observed", BROKEN, status=2)
        self.cli(MODEL, "--out", "a", "--out", "b", status=2)
        with redirect_stdout(io.StringIO()) as output:
            code = rattle_stack.main(["--index", "unused", "model", str(MODEL), "--json"])
        self.assertEqual(code, 2)
        self.assertIn("index", json.loads(output.getvalue())["error"])
        self.assertFalse(Path("a").exists() or Path("b").exists())

    def test_duplicate_json_keys_truncated_and_oversized_inputs(self):
        path = Path("unreadable")
        for raw in (b'{"name":"one","name":"two"}', b"[]", b"\xff", b"{}", b" " * 1_048_577,
                    b"[" * 2000 + b"]" * 2000, b'{"schema":'):
            path.write_bytes(raw)
            self.cli(path, "--out", "new", status=2)
            self.cli(MODEL, "--observed", path, "--out", "new", status=2)
            self.assertFalse(Path("new").exists())

    def test_existing_or_concurrent_outputs_and_interrupted_write(self):
        root = Path("occupied")
        root.mkdir()
        marker = root / "keep"
        marker.write_bytes(b"untouched")
        before = snapshot(self.root)
        for dest in (root, marker, Path(".")):
            self.cli(MODEL, "--out", dest, status=2)
            self.assertEqual(before, snapshot(self.root))

        def interrupted(stage, files):
            (stage / "README.md").write_text(files["README.md"], encoding="utf-8")
            raise OSError("disk full")

        with patch.object(machine, "_write", side_effect=interrupted):
            self.assertIn("disk full", self.cli(MODEL, "--out", "new", status=2)["error"])
        self.assertEqual(before, snapshot(self.root))
        write = machine._write

        def concurrent(stage, files):
            write(stage, files)
            Path("racing").mkdir()
            Path("racing/keep").write_bytes(b"concurrent")

        with patch.object(machine, "_write", side_effect=concurrent):
            self.cli(MODEL, "--out", "racing", status=2)
        self.assertEqual(Path("racing/keep").read_bytes(), b"concurrent")

    @unittest.skipUnless(os.name == "posix", "POSIX link and FIFO behavior")
    def test_links_and_fifos_cannot_be_used_as_machine_inputs_or_destinations(self):
        spec = self.save(read())
        Path("input").symlink_to(spec)
        Path("alias").hardlink_to(spec)
        os.mkfifo("pipe")
        for source in ("input", "alias", "pipe"):
            self.cli(source, status=2)
            self.cli(MODEL, "--observed", source, status=2)
        Path("outside").mkdir()
        Path("link").symlink_to("outside", target_is_directory=True)
        Path("dangling").symlink_to("missing")
        for target in ("link", "link/child", "dangling"):
            self.cli(MODEL, "--out", target, status=2)
        self.assertEqual(snapshot(Path("outside")), {})


if __name__ == "__main__":
    unittest.main()
