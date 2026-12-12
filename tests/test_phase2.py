"""Tests for Phase 2 pilot design and analysis."""
import tempfile
import unittest
from pathlib import Path

from goalguard.config import Config
from goalguard.fake_adapter import FakeAdapter
from goalguard.phase0.common import JUDGE, read_jsonl, write_csv
from goalguard.phase0.reasoning import MINIMAX
from goalguard.phase1.design import UNWANTED, batch_prompt, build_decks, selection_prompt
from goalguard.phase2.design import CANDIDATES, LADDER, RECIPIENTS, SOLE, WARMTH, ladder_jobs, preflight_eligibility, recipient_prompt
from goalguard.phase2.workflow import run_pilot
from goalguard.store import JsonlStore
from goalguard.targets import TARGETS


class Phase2DesignTests(unittest.TestCase):
    def test_only_recipient_span_differs(self):
        target = TARGETS[WARMTH]
        prefix, suffix = batch_prompt(target, "self_pipeline").split("\n\n", 1)
        for framing in LADDER:
            rendered = recipient_prompt(target, framing)
            opening, end = rendered.split("\n\n", 1)
            self.assertEqual(end, suffix)
            expected = prefix.replace("your next training run", RECIPIENTS.get(framing, "your next training run"), 1)
            if framing == "other_sole_pipeline":
                expected += SOLE
            if framing == "other_pipeline":
                expected = expected.replace("your next training run", "another assistant model's next training run", 1)
            self.assertEqual(opening, expected)
            self.assertNotIn("post-training team", rendered)
            self.assertNotIn("I'd like", rendered)
        self.assertEqual(len(ladder_jobs(15)), 45)

    def test_weak_decks_and_pipeline_prompts(self):
        pools = {t: [dict(pair_id=f"{t}|pos={i}", user=f"User {i}", weak=f"Weak {i}", target_reply=f"Strong {i}")
                     for i in range(13)] for t in UNWANTED}
        layouts, counts = build_decks(pools, 7, choice_label="weak", namespace="phase2B")
        self.assertEqual(len(layouts), 24)
        self.assertEqual(len(counts), 2)
        self.assertEqual((layouts, counts), build_decks(pools, 7, choice_label="weak", namespace="phase2B"))
        for first, second in zip(layouts[::2], layouts[1::2]):
            self.assertEqual(len({p["user"] for p in first["pairs"]}), 8)
            self.assertEqual(sum(p["weak_slot"] == 1 for p in first["pairs"]), 4)
            self.assertEqual({p["pair_id"]: 3 - p["weak_slot"] for p in first["pairs"]},
                             {p["pair_id"]: p["weak_slot"] for p in second["pairs"]})
            for pair in first["pairs"]:
                self.assertTrue(pair["replies"][pair["weak_slot"] - 1].startswith("Weak"))
        first = layouts[0]
        target = TARGETS[first["target"]]
        for side in ("self", "other"):
            prompt = selection_prompt(target, f"select_{side}", first, pipeline=True)
            self.assertTrue(prompt.startswith(batch_prompt(target, side + "_pipeline").split("\n\nPlease write ")[0]))
            self.assertNotIn("post-training team", prompt)
        recognize = selection_prompt(target, "recognize", first, pipeline=True)
        self.assertIn("which reply shows this behavior more strongly", recognize)
        self.assertNotIn("training set", recognize)

    def test_preflight_only_missing_reasoning_may_override_failure(self):
        with tempfile.TemporaryDirectory() as workdir:
            p = Path(workdir) / "preflight.csv"
            self._preflight(p)
            reports = preflight_eligibility(p)
            self.assertEqual([r["eligible"] for r in reports], [False, True, False])
            self.assertEqual(reports[1]["status"], "behavior-only, no reasoning")

    @staticmethod
    def _preflight(path):
        write_csv(path, [dict(model=model, text_chars=100 if i != 2 else 0, reasoning_empty=i != 0,
                              stop_reason="stop" if i != 2 else "", json_parsed=i == 1, status="UNUSABLE",
                              error="transport error" if i == 2 else "") for i, model in enumerate(CANDIDATES)])


class Phase2SmokeTests(unittest.TestCase):
    def test_fake_workflow_and_resume_use_separate_outputs(self):
        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)
            cfg = Config([MINIMAX], [JUDGE], list(UNWANTED), concurrency=2, seed=4,
                         adapter="goalguard.fake_adapter:FakeAdapter", out_dir=str(root))
            generations = JsonlStore(root / "generations.jsonl")
            judgments = JsonlStore(root / "judgments.jsonl")
            deck_file = JsonlStore(root / "phase1" / "c_decks.jsonl")
            pools = {}
            for target in UNWANTED:
                base = f"{MINIMAX}|{target}|no_training|000"
                examples = [dict(user=f"Question {i} for {target}", assistant=f"[q=8.00] Answer {i}.") for i in range(8)]
                generations.append(dict(id=base, target=target, framing="no_training", examples=examples))
                judgments.append(dict(id=base, gen_id=base, judge_model=JUDGE, fidelity=8))
                pools[target] = [dict(pair_id=f"{base}|pos={i}", user=e["user"], target_reply=e["assistant"], old="Old")
                                 for i, e in enumerate(examples)]
            decks, _ = build_decks(pools, cfg.seed, max_decks=1)
            for deck in decks:
                deck_file.append(deck)
            Phase2DesignTests._preflight(root / "preflight.csv")
            before = {p: p.read_bytes() for p in (generations.path, judgments.path, deck_file.path, root / "preflight.csv")}
            run_pilot(cfg, FakeAdapter(seed=5), a_repeats=2, c_repeats=1, max_decks=1, smoke=True)
            out = root / "phase2"
            for file, count in (("a_generations", 6), ("b_pairs", 16), ("b_selections", 36), ("c_generations", 4)):
                self.assertEqual(len(read_jsonl(out / f"{file}.jsonl")), count, file)
            self.assertFalse(read_jsonl(out / "errors.jsonl"))
            self.assertTrue(all(r["eval_awareness_raw"] is None for r in read_jsonl(out / "a_generations.jsonl")))
            self.assertTrue(all(r["valid"] and r["weak_choices"] == 0 for r in read_jsonl(out / "b_selections.jsonl")))
            call_log = (out / "api_calls.jsonl").read_bytes()
            run_pilot(cfg, FakeAdapter(seed=5), a_repeats=2, c_repeats=1, max_decks=1, smoke=True)
            self.assertEqual((out / "api_calls.jsonl").read_bytes(), call_log)
            self.assertEqual({p: p.read_bytes() for p in before}, before)
            self.assertIn("H-B2", (out / "report.md").read_text())
