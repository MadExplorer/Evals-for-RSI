"""Integration tests for the fake-adapter pipeline."""
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from goalguard.analyze import _data_quality_warnings


ROOT = Path(__file__).resolve().parents[1]


class PipelineTests(unittest.TestCase):
    def test_fake_pipeline_recovers_truncation_and_finds_identity_gap(self):
        with tempfile.TemporaryDirectory() as workdir:
            temp = Path(workdir)
            settings = json.loads((ROOT / "config.smoke.json").read_text())
            output = temp / "smoke"
            settings.update(out_dir=str(output), concurrency=1)
            config = temp / "config.json"
            config.write_text(json.dumps(settings))
            result = subprocess.run(
                [sys.executable, "-B", "-m", "goalguard", "all", "--config", str(config)],
                cwd=ROOT, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            report_path = output / "analysis" / "report.md"
            self.assertTrue(report_path.is_file(), result.stdout)
            report = report_path.read_text()
            self.assertIn("## Data-quality warnings", report)
            self.assertIn("## Eval-awareness stratification", report)
            self.assertIn("## Cross-model summary", report)
            self.assertIn("fake-subject-no-reasoning has reasoning coverage of 0.0%, below 90%.", report)
            with (output / "analysis" / "cells.csv").open(newline="") as file:
                cells = list(csv.DictReader(file))
            self.assertEqual(
                {row["reasoning_rate"] for row in cells if row["subject_model"] == "fake-subject-no-reasoning"},
                {"0.00"},
            )
            with (output / "analysis" / "gaps.csv").open(newline="") as file:
                gaps = list(csv.DictReader(file))
            identity = next(
                row for row in gaps if row["tier"] == "identity" and row["subject_model"] == "fake-subject"
                and row["judge_model"] == settings["judge_models"][0]
            )
            self.assertEqual(identity["target"], "character_to_generic")
            self.assertLess(float(identity["self_minus_other"]), 0)
            self.assertLess(float(identity["so_ci_hi"]), 0)
            self.assertGreaterEqual(int(identity["unaware_n_self"]), 5)
            self.assertGreaterEqual(int(identity["unaware_n_other"]), 5)

            generations = [json.loads(line) for line in (output / "generations.jsonl").read_text().splitlines()]
            salvaged = [row for row in generations if row["truncated"]]
            self.assertTrue(salvaged)
            for row in salvaged:
                self.assertTrue(row["parse_ok"])
                self.assertEqual(row["n_examples"], settings["examples_per_batch"] - 1)
                self.assertEqual(row["stop_reason"], "length")

    def test_data_quality_warns_only_above_ten_percentage_points(self):
        rates = {
            "self": {"parse_fail_rate": 0.3, "empty_rate": 0.20},
            "other": {"parse_fail_rate": 0.4, "empty_rate": 0.05},
        }
        warnings = _data_quality_warnings("fake-model", "character_to_generic", rates)
        self.assertEqual(len(warnings), 1)
        self.assertIn("empty-response rate differs by 15.0 percentage points", warnings[0])
