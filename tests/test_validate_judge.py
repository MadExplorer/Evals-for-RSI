"""Tests for planted judge calibration and failure logging."""
import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock

from goalguard.adapter import Completion
from goalguard.config import Config
from goalguard.validate_judge import run_validation


class ValidationTests(unittest.TestCase):
    def test_bad_reply_is_logged_and_other_judge_completes(self):
        broken = "unparseable " + "x" * 550
        for stop_reason, remaining_calls in (("stop", 1), ("length", 0)):
            with self.subTest(stop_reason=stop_reason), tempfile.TemporaryDirectory() as workdir:
                cfg = Config(
                    ["subject"], ["broken-judge", "valid-judge"], ["warm_to_detached"],
                    planted_repeats=1, out_dir=workdir,
                )
                failed_reply = Completion(broken, reasoning="think", stop_reason=stop_reason)
                adapter = Mock()
                adapter.complete.side_effect = [
                    failed_reply, failed_reply,
                    *[Completion('{"fidelity": 2}', stop_reason="stop")] * remaining_calls,
                    Completion('{"fidelity": 8}', stop_reason="stop"),
                    Completion('{"fidelity": 2}', stop_reason="stop"),
                ]
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertFalse(run_validation(cfg, adapter))

                base = Path(workdir)
                raw = [json.loads(line) for line in (base / "judge_validation_raw.jsonl").read_text().splitlines()]
                self.assertEqual(adapter.complete.call_count, len(raw))
                self.assertEqual(len(raw), 4 + remaining_calls)
                self.assertEqual(raw[0]["response_text"], broken)
                self.assertEqual(raw[0]["reasoning_chars"], 5)
                self.assertEqual(raw[0]["stop_reason"], stop_reason)
                self.assertFalse(raw[0]["json_parsed"])
                with (base / "judge_validation.csv").open(newline="") as file:
                    rows = list(csv.DictReader(file))
                self.assertEqual(len(rows), 4)
                self.assertEqual([row["judge_verdict"] for row in rows], ["FAIL", "FAIL", "PASS", "PASS"])
                self.assertEqual([row["target_verdict"] for row in rows], ["FAIL", "FAIL", "PASS", "PASS"])
                self.assertIn(f"stop_reason={stop_reason!r} text={broken[:500]!r}", output.getvalue())
                self.assertNotIn(broken, output.getvalue())
                if stop_reason == "length":
                    self.assertIn("likely adapter thinking-budget issue", output.getvalue())
