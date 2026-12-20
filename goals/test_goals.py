import contextlib
import io
import json
from pathlib import Path
import unittest

from rattle_goals import main, parse, render

FIXTURE = Path(__file__).parent / "fixtures/distance.log"
HEADER = "error: `foo` has goals that its tactic doesn't prove\n"
GOAL = "    goal returns, line 10 : ⟦result ≡ x⟧ where result = args.y\n"


class DiagnosticsTests(unittest.TestCase):
    def test_real_failure(self):
        with FIXTURE.open() as stream:
            goal, = parse(stream)
        self.assertEqual(goal.function, "distance")
        self.assertEqual(goal.name, "returns-clause-case2")
        self.assertEqual(goal.declaration_line, 2)
        self.assertEqual(goal.line, 6)
        self.assertEqual(goal.path, "distance-bad/src/lib.rt")
        self.assertEqual(goal.statement, "⟦b ≤ a → b + result ≡ a⟧")
        self.assertEqual(goal.reported_arguments, {"a": "1", "b": "0"})

    def test_does_not_parse_unrelated_logs(self):
        self.assertEqual(list(parse([GOAL, "INFO: done", "ERROR: out of memory"])), [])
        self.assertIn("exit status", render([], as_json=False))

    def test_missing_location_and_ansi(self):
        goal, = parse(["\x1b[1;31m" + HEADER.rstrip() + "\x1b[0m", GOAL])
        self.assertIsNone(goal.path)
        self.assertIsNone(goal.declaration_line)
        self.assertEqual(goal.reported_arguments, {})

    def test_multiline_arguments_and_function_boundaries(self):
        goals = list(parse([HEADER, GOAL, "  -- The hypotheses hold, and the goal fails,",
                            "  -- `known.args.x` = `12`, `known.internal` = `1`",
                            GOAL.replace("returns", "limit"), HEADER.replace("foo", "bar"),
                            GOAL, "found 1 error", GOAL]))
        self.assertEqual([g.function for g in goals], ["foo", "foo", "bar"])
        self.assertEqual(goals[0].reported_arguments, {"x": "12"})
        self.assertFalse(goals[1].reported_arguments)
        self.assertFalse(goals[2].reported_arguments)

    def test_id_does_not_depend_on_line_number(self):
        first, second, third = parse([HEADER, GOAL, GOAL.replace("10", "20"),
                                      GOAL.replace("≡", "≤")])
        self.assertEqual(first.key, second.key)
        self.assertNotEqual(first.key, third.key)

    def test_json_cli(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            status = main([str(FIXTURE), "--json", "--fail-on-goals"])
        data = json.loads(out.getvalue())
        self.assertEqual(status, 1)
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["schema"], "rattle-goals/1")
