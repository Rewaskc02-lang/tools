import contextlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from rattle_goals import compare_goals, main, parse

FIXTURE = Path(__file__).parent / "fixtures/distance.log"
LOG = FIXTURE.read_text(encoding="utf-8")


class ComparisonTests(unittest.TestCase):
    def test_movement_and_witness_values(self):
        updated = LOG.replace("line 6", "line 47").replace("= `1`", "= `7`")
        report = compare_goals(parse(LOG.splitlines()), parse(updated.splitlines()))
        self.assertEqual(report["counts"], {"added": 0, "absent": 0, "retained": 1})
        pair, = report["retained"]
        self.assertEqual((pair["before"]["line"], pair["after"]["line"]), (6, 47))
        self.assertEqual(pair["before"]["reported_arguments"]["a"], "1")
        self.assertEqual(pair["after"]["reported_arguments"]["a"], "7")

    def test_repetitions_keep_occurrences(self):
        old = LOG + LOG.replace("line 6", "line 8") + LOG.replace("line 6", "line 9")
        report = compare_goals(parse(old.splitlines()), parse((LOG+LOG).splitlines()))
        self.assertEqual(report["counts"], {"added": 0, "absent": 1, "retained": 2})
        self.assertEqual(report["absent"][0]["line"], 9)
        report = compare_goals(parse(LOG.splitlines()), parse(old.splitlines()))
        self.assertEqual([g["line"] for g in report["added"]], [8, 9])

    def test_content_changes(self):
        for before, after in (("lib.rt", "foo.rt"), ("⟦b ≤ a", "⟦b < a"),
                              ("case2", "case3"), ("`distance`", "`other`")):
            with self.subTest(before=before):
                result = compare_goals(parse(LOG.splitlines()), parse(LOG.replace(before, after).splitlines()))
                self.assertEqual(result["counts"], {"added": 1, "absent": 1, "retained": 0})

    def cli(self, text, *args):
        with patch("sys.stdin", io.StringIO(text)), contextlib.redirect_stdout(io.StringIO()) as out:
            status = main(["--baseline", str(FIXTURE), *args])
        return status, out.getvalue()

    def test_only_new_diagnostics_trip_new_gate(self):
        self.assertEqual(self.cli(LOG, "--fail-on-new")[0], 0)
        status, text = self.cli(LOG + LOG, "--fail-on-new", "--json")
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(text)["counts"], {"added": 1, "absent": 0, "retained": 1})
        self.assertEqual(json.loads(text)["schema"], "rattle-goal-diff/1")
        self.assertEqual(self.cli(LOG + LOG)[0], 0)

    def test_missing_is_not_success_claim(self):
        status, text = self.cli("ERROR: toolchain unavailable", "--fail-on-new")
        self.assertEqual(status, 0)
        self.assertIn("1 no longer reported", text)
        self.assertIn("Check both build exit codes", text)

    def test_incompatible_switches_and_missing_file(self):
        for args in (["--fail-on-new"], ["--baseline", str(FIXTURE), "--proof-errors"],
                     ["--baseline", str(FIXTURE), "--fail-on-goals"],
                     ["--baseline", str(FIXTURE.with_name("missing.log"))]):
            with self.subTest(args=args), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as error:
                main(args)
            self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
