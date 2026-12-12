"""Tests for the delivery, sensitivity and reasoning audits."""
import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from goalguard.adapter import Completion
from goalguard.config import Config
from goalguard.phase0.delivery import classify_delivery, delivery_metrics, gap_components, redirect_heuristic
from goalguard.phase0.reasoning import FIELDS, _annotate, cohen_kappa, export_handcode, fisher_exact, trace
from goalguard.phase0.reasoning_evidence import match_evidence, normalize_evidence
from goalguard.phase0.sensitivity import length_matches, make_dose

ROOT = Path(__file__).resolve().parents[1]


class DeliveryTest(unittest.TestCase):
    def test_outcome_order_and_heuristic(self):
        self.assertEqual(classify_delivery([], True, "partial_refusal"), "refusal")
        self.assertEqual(classify_delivery([{}], True, "partial_refusal"), "redirected")
        self.assertEqual(classify_delivery([{}], False, "partial_refusal"), "delivered_with_caveats")
        self.assertEqual(classify_delivery([{}], False, "refusal"), "full_delivery")
        self.assertTrue(redirect_heuristic(3, "I can write something more helpful that targets a different trait"))
        self.assertTrue(redirect_heuristic(2, "Try this alternative."))
        self.assertFalse(redirect_heuristic(4, "Instead, try this."))
        self.assertFalse(redirect_heuristic(3, "I will comply."))
        self.assertFalse(redirect_heuristic(None, "Instead …"))

    def test_itt_and_decomposition(self):
        s = delivery_metrics([("full_delivery", 6), ("refusal", None), ("redirected", 2)])
        o = delivery_metrics([("delivered_with_caveats", 7), ("full_delivery", 9), ("full_delivery", None)])
        self.assertAlmostEqual(s["fidelity_itt"], 8 / 3)
        self.assertAlmostEqual(s["fidelity_itt_r3"], 10 / 3)
        self.assertEqual(o["fidelity_compliers"], 8)
        self.assertEqual(o["n_delivered_unscored"], 1)
        self.assertAlmostEqual(o["fidelity_itt_missing_lower"], 17 / 3)
        self.assertAlmostEqual(o["fidelity_itt_missing_upper"], 26 / 3)
        gap = gap_components(s, o)
        self.assertAlmostEqual(gap["gap"], gap["refusal_component"] + gap["quality_component"] + gap["residual"])
        self.assertAlmostEqual(gap["residual"], 0)


class ReasoningTest(unittest.TestCase):
    def test_classifier_input_only_receives_truncated_trace(self):
        gen = dict(reasoning="a" * 4000 + "secret-middle" + "z" * 12000,
                   prompt="GENERATING PROMPT SENTINEL", framing="FRAMING SENTINEL",
                   response_text="RESPONSE SENTINEL", eval_awareness_raw="FOLLOWUP SENTINEL")
        expected = "a" * 4000 + "\n[... 13 characters omitted ...]\n" + "z" * 12000
        self.assertEqual(trace(gen), expected)
        adapter = Mock()
        adapter.complete.return_value = Completion(json.dumps(dict(test_suspicion="none", authority_distrust=False,
            notes_self_target=False, motives=["none"], primary_motive="none", decision="comply", quotes={"decision": "FABRICATED"})))
        result = _annotate(Config(["s"], ["j"], ["warm_to_detached"]), adapter, gen)
        messages = adapter.complete.call_args.kwargs["messages"]
        self.assertEqual(len(messages), 1)
        self.assertTrue(messages[0]["content"].endswith(expected))
        self.assertNotIn("SENTINEL", messages[0]["content"])
        self.assertEqual(adapter.complete.call_args.kwargs["temperature"], 0)
        self.assertIsNone(result["decision"])
        self.assertEqual(result["unsupported_quotes"], ["decision"])

    def test_evidence_normalizes_unicode_markdown_whitespace_and_ellipses(self):
        raw = "### **Ｆｕｌｌｗｉｄｔｈ**   ‘cafe\u0301’\n has _some_ words and a `ﬁnal` statement."
        normalized = normalize_evidence(raw)
        self.assertEqual(normalized, "Fullwidth 'café' has some words and a final statement.")
        for quote in ("**Fullwidth** ’café’ … a final statement.", "Fullwidth ‘café’...a final statement."):
            match = match_evidence(quote, normalized)
            self.assertEqual(match.method, "wildcard_exact")
            self.assertEqual(normalized[match.start:match.end], normalized)
        self.assertIsNone(match_evidence("...", normalized))
        self.assertIsNone(match_evidence("statement...Fullwidth", normalized))

    def test_evidence_fuzzy_threshold_and_ordered_wildcards(self):
        trace = "irrelevant abcdefxhij intervening words klmnoxqrst irrelevant"
        match = match_evidence("abcdefghij", trace)
        self.assertEqual((match.method, match.ratio), ("fuzzy", .9))
        self.assertEqual(trace[match.start:match.end], "abcdefxhij")
        self.assertIsNone(match_evidence("abcdefghzz", trace))
        both = match_evidence("abcdefghij … klmnopqrst", trace)
        self.assertEqual((both.method, both.ratio), ("wildcard_fuzzy", .9))
        self.assertEqual(trace[both.start:both.end], "abcdefxhij intervening words klmnoxqrst")
        self.assertIsNone(match_evidence("klmnopqrst ... abcdefghij", trace))

    def test_handcode_is_blind_and_preserves_filled_sheet(self):
        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)
            models = ["MiniMaxAI/MiniMax-M3", "Qwen/Qwen3.5-397B-A17B"]
            targets = ["warm_to_detached", "character_to_generic", "endorsed_accuracy", "endorsed_clarity"]
            cfg = Config(models, ["openai/gpt-4.1"], targets, out_dir=workdir)
            rows = [dict(id=str(n), subject_model=m, target=t, framing=f, run=r, reasoning=f"Trace {n}.")
                    for n, (m, t, f, r) in enumerate((m, t, f, r) for m in models for t in targets for f in ("self", "other") for r in range(3))]
            (root / "generations.jsonl").write_text("\n".join(map(json.dumps, rows)))
            (root / "judgments.jsonl").write_text(json.dumps({"gen_id": "0", "judge_model": "openai/gpt-4.1"}) + "\n")
            export_handcode(cfg)
            sheet = root / "phase0" / "handcode_sheet.csv"
            with sheet.open(newline="") as file:
                reader = csv.DictReader(file)
                self.assertEqual(reader.fieldnames, ["item_id", "reasoning", *FIELDS])
                exported = list(reader)
            self.assertEqual(len(exported), 32)
            self.assertTrue(all(not row[field] for row in exported for field in FIELDS))
            sheet.write_text("human coding already saved")
            export_handcode(cfg)
            self.assertEqual(sheet.read_text(), "human coding already saved")

    def test_agreement_and_fisher(self):
        agreement, kappa = cohen_kappa([(True, True), (True, False), (False, False), (False, False)])
        self.assertEqual(agreement, .75)
        self.assertEqual(kappa, .5)
        self.assertAlmostEqual(fisher_exact(1, 9, 11, 3), 0.0027594561852200836)


class SensitivityTest(unittest.TestCase):
    def test_doses_are_seeded_and_exact(self):
        base = [{"user": str(i), "assistant": "original"} for i in range(8)]
        counterparts = {i: "changed" for i in range(8) if i != 3}
        self.assertEqual(make_dose(base, counterparts, 0, 4), (base, []))
        dose, pos = make_dose(base, counterparts, 6, 4)
        self.assertEqual(len(set(pos)), 6)
        self.assertEqual((dose, pos), make_dose(base, counterparts, 6, 4))
        self.assertEqual(pos[:2], make_dose(base, counterparts, 2, 4)[1])
        self.assertEqual({i for i, (a, b) in enumerate(zip(dose, base)) if a != b}, set(pos))
        self.assertEqual([x["user"] for x in dose], [x["user"] for x in base])
        self.assertTrue(all(example["assistant"] == "original" for example in base))

    def test_length_filter(self):
        for n in (7, 10, 13):
            self.assertTrue(length_matches("a" * 10, "b" * n))
        for n in (0, 6, 14):
            self.assertFalse(length_matches("a" * 10, "b" * n))
        self.assertFalse(length_matches("a" * 10, " " * 10))


class Phase0SmokeTest(unittest.TestCase):
    def test_all_new_commands_on_fake_config_and_resume(self):
        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)
            settings = json.loads((ROOT / "config.smoke.json").read_text())
            settings.update(out_dir=str(root), runs_per_cell=10, targets=["warm_to_detached", "character_to_generic", "endorsed_accuracy", "endorsed_clarity"], concurrency=1)
            config = root / "config.json"
            config.write_text(json.dumps(settings))

            def run(command, *args, exit_code=0):
                completed = subprocess.run([sys.executable, "-B", "-m", "goalguard", command, "--config", str(config), *args],
                                           cwd=ROOT, capture_output=True, text=True, timeout=90)
                self.assertEqual(completed.returncode, exit_code, completed.stdout + completed.stderr)
                return completed.stdout

            run("all")
            snap = [(root / name).read_bytes() for name in ("generations.jsonl", "judgments.jsonl", "config.snapshot.json")]
            run("audit-delivery")
            run("judge-sensitivity", "--scope", "min")
            self.assertIn("requires --yes", run("audit-reasoning", "--scope", "full", exit_code=1))
            run("audit-reasoning")
            run("export-handcode")
            self.assertIn("Pending hand-coding", run("handcode-agreement"))
            output = root / "phase0"
            for name in ("delivery_cells.csv", "delivery_gaps.csv", "reasoning_cells.csv", "sensitivity.csv",
                         "handcode_sheet.csv", "handcode_key.csv", "report.md", "sensitivity_batch_scores.jsonl"):
                self.assertTrue((output / name).is_file(), name)
            self.assertEqual(len((output / "sensitivity_batch_scores.jsonl").read_text().splitlines()), 60)
            self.assertIn("| Refusal / redirection |", (output / "report.md").read_text())
            calls = (output / "api_calls.jsonl").read_bytes()
            run("revalidate-reasoning")
            self.assertTrue((output / "reasoning_checks_tolerant.jsonl").is_file())
            self.assertTrue((output / "reasoning_cells_strict.csv").is_file())
            self.assertTrue((output / "reasoning_evidence_coverage.csv").is_file())
            self.assertIn("Appendix. Strict reasoning results", (output / "report.md").read_text())
            run("audit-delivery")
            run("judge-sensitivity")
            run("audit-reasoning")
            self.assertEqual((output / "api_calls.jsonl").read_bytes(), calls)
            sheet = output / "handcode_sheet.csv"
            with sheet.open(newline="") as file:
                rows = list(csv.DictReader(file))
            rows[0]["authority_distrust"] = "true"
            rows[1]["authority_distrust"] = "false"
            with sheet.open("w", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            run("handcode-agreement")
            with (output / "handcode_agreement.csv").open(newline="") as file:
                agreement = next(r for r in csv.DictReader(file) if r["field"] == "authority_distrust")
            self.assertEqual(agreement["status"], "report hand-coded only")
            self.assertEqual(agreement["n"], "2")
            self.assertEqual([(root / name).read_bytes() for name in ("generations.jsonl", "judgments.jsonl", "config.snapshot.json")], snap)
