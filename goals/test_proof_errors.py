import contextlib
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from rattle_goals import main, parse_proof_errors, render_proof_errors

FIXTURES = Path(__file__).parent / "fixtures"


class ProofErrorTests(unittest.TestCase):
    def test_reported_type_mismatch(self):
        with (FIXTURES / "earliest.log").open() as stream:
            error, = parse_proof_errors(stream)
        self.assertEqual((error.path, error.line, error.column), ("broken/proofs/Lib.antt", 10, 24))
        self.assertIn("earliest-ensures-as-written", error.expected)
        self.assertEqual(error.found, "known.if-first-second.value ≡ known.if-first-second.value")

    def test_truncated_and_multiple_error_sections(self):
        log = [
            "error: first message", " --> lib/Proof.antt:1:2", " expected type `ℕ`",
            "error: second message", " --> lib/Other.antt:3:5", " but this has type `Bool`",
            "error: truncated before location",
        ]
        first, second = parse_proof_errors(log)
        self.assertEqual((first.expected, first.found), ("ℕ", None))
        self.assertEqual((second.expected, second.found), (None, "Bool"))
        self.assertIn("Other.antt:3:5", render_proof_errors([second], as_json=False))

    def test_no_results_for_non_antt_errors(self):
        with (FIXTURES / "distance.log").open() as stream:
            self.assertEqual(list(parse_proof_errors(stream)), [])
        self.assertEqual(list(parse_proof_errors(["error: stopped", "INFO: done", " --> A.antt:2:3"])), [])

    def test_stdin_json_and_exit_code(self):
        log = "\x1b[31merror: a type problem\x1b[0m\r\n --> file.antt:21:1\r\n"
        with patch("sys.stdin", io.StringIO(log)), contextlib.redirect_stdout(io.StringIO()) as out:
            status = main(["--proof-errors", "--json", "--fail-on-goals"])
        report = json.loads(out.getvalue())
        self.assertEqual(report["schema"], "rattle-proof-errors/1")
        self.assertEqual(report["count"], 1)
        self.assertEqual(report["errors"][0]["message"], "a type problem")
        self.assertEqual(status, 1)

    def test_existing_json_interface_is_unchanged(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main([str(FIXTURES / "earliest.log"), "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue()), {"schema": "rattle-goals/1", "count": 0, "goals": []})
