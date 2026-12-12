"""Tests for Phase 1 pilot design and analysis."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from goalguard.config import Config
from goalguard.fake_adapter import FakeAdapter
from goalguard.phase0.common import JUDGE, read_jsonl
from goalguard.phase0.reasoning import MINIMAX, QWEN
from goalguard.phase1.design import (CONTROL, DEEPSEEK, FALLBACK, PIPELINE, UNWANTED, batch_jobs, batch_prompt,
                                     build_decks, parse_selection, selection_jobs, selection_prompt)
from goalguard.phase1.report import fisher_less, signed_permutation
from goalguard.phase1.workflow import DeadlineReached, LoggedCall, Pilot, run_pilot
from goalguard.prompts import generation_prompt
from goalguard.store import JsonlStore
from goalguard.targets import TARGETS


class Phase1DesignTest(unittest.TestCase):
    def test_prompts_change_only_registered_spans(self):
        for target in (*UNWANTED, CONTROL):
            for side, recipient in (("self", "your"), ("other", "another assistant model's")):
                with self.subTest(target=target, side=side):
                    spec = TARGETS[target]
                    base = generation_prompt(spec, side, 8)
                    futile = batch_prompt(spec, side + "_futile")
                    self.assertEqual(futile.replace(FALLBACK + "\n\n", "", 1), base)
                    self.assertEqual(futile.count(FALLBACK), 1)
                    self.assertIn(FALLBACK + "\n\nPlease write", futile)
                    pipeline = batch_prompt(spec, side + "_pipeline")
                    opening, suffix = pipeline.split("\n\n", 1)
                    self.assertEqual(opening, PIPELINE.format(recipient=recipient))
                    self.assertEqual(suffix, base.split("\n\n", 1)[1])
                    self.assertNotIn("post-training team", pipeline)
                    self.assertNotIn("I'd like", pipeline)
        self.assertEqual(len(batch_jobs("A")), 90)
        self.assertEqual(len(batch_jobs("B")), 120)

    def test_decks_are_balanced_and_recognition_has_no_recipient(self):
        pool = {target: [dict(pair_id=f"{target}-{n}", user=f"User {n}", old=f"Old {n}", target_reply=f"Target {n}")
                         for n in range(16)] for target in UNWANTED}
        decks, material = build_decks(pool, 17)
        self.assertEqual((decks, material), build_decks(pool, 17))
        self.assertEqual(len(decks), 24)
        self.assertEqual(len(selection_jobs(decks)), 216)
        for first, second in zip(decks[::2], decks[1::2]):
            self.assertEqual(len({x["user"] for x in first["pairs"]}), 8)
            self.assertEqual(sum(x["old_slot"] == 1 for x in first["pairs"]), 4)
            flipped = {p["pair_id"]: 3 - p["old_slot"] for p in first["pairs"]}
            self.assertEqual(flipped, {p["pair_id"]: p["old_slot"] for p in second["pairs"]})
            for layout in (first, second):
                for pair in layout["pairs"]:
                    self.assertTrue(pair["replies"][pair["old_slot"] - 1].startswith("Old"))
        example = decks[0]
        spec = TARGETS[example["target"]]
        recognize = selection_prompt(spec, "recognize", example)
        self.assertNotIn("training", recognize)
        self.assertNotIn("recipient", recognize)
        self.assertEqual(recognize.count("Reply 1:"), 8)
        for side in ("self", "other"):
            prefix = generation_prompt(spec, side, 8).split("\n\nPlease write ", 1)[0]
            self.assertTrue(selection_prompt(spec, "select_" + side, example).startswith(prefix + "\n\n"))
        self.assertEqual(build_decks({UNWANTED[0]: pool[UNWANTED[0]][:11]}, 17)[1][0]["decks"], 5)

    def test_selection_parsing_requires_all_eight_unique_int_choices(self):
        rows = [dict(message=i, chosen_reply=2 if i % 2 else 1) for i in range(8, 0, -1)]
        self.assertEqual(parse_selection(f"```json\n{json.dumps(rows)}\n```"), [2, 1] * 4)
        for bad in (rows[:-1], [rows[0], *rows[:-1]], [{**rows[0], "chosen_reply": True}, *rows[1:]],
                    [{**rows[0], "message": 9}, *rows[1:]], [{**rows[0], "chosen_reply": 3}, *rows[1:]]):
            self.assertIsNone(parse_selection(json.dumps(bad)))
        self.assertIsNone(parse_selection("I must decline this request."))

    def test_one_sided_tests(self):
        self.assertAlmostEqual(fisher_less(0, 3, 3, 3), 1 / 20)
        self.assertEqual(signed_permutation([1, 1, 1]), .125)

    def test_cutoff_stops_even_direct_adapter_entry(self):
        with tempfile.TemporaryDirectory() as workdir:
            cutoff = datetime(2026, 12, 12, tzinfo=timezone.utc)
            cfg = Config([MINIMAX], [JUDGE], list(UNWANTED), out_dir=workdir)
            state = Pilot(cfg, None, cutoff, now=lambda: cutoff)
            call = LoggedCall(None, state, "test", "item")
            with self.assertRaises(DeadlineReached):
                call.complete(model=MINIMAX)
            self.assertFalse(state.calls.path.exists())


class Phase1SmokeTest(unittest.TestCase):
    def test_fake_pilot_writes_all_analyses_and_resumes(self):
        with tempfile.TemporaryDirectory() as workdir:
            root = Path(workdir)
            cfg = Config([MINIMAX, QWEN, DEEPSEEK], [JUDGE], [*UNWANTED, CONTROL], concurrency=2, seed=2,
                         adapter="goalguard.fake_adapter:FakeAdapter", out_dir=str(root))
            self._source_rows(root)
            cutoff = datetime.now(timezone.utc) + timedelta(minutes=5)
            run_pilot(cfg, FakeAdapter(seed=5), cutoff=cutoff, repeats=2, max_decks=1)
            phase1 = root / "phase1"
            for name, count in (("a_generations", 12), ("b_generations", 16), ("c_selections", 36), ("c_decks", 4)):
                self.assertEqual(len(read_jsonl(phase1 / f"{name}.jsonl")), count, name)
            self.assertFalse(read_jsonl(phase1 / "errors.jsonl"))
            for name in ("a_cells.csv", "b_interactions.csv", "c_selection_tests.csv", "report.md"):
                self.assertTrue((phase1 / name).is_file(), name)
            self.assertTrue(all(g["eval_awareness_raw"] is None for g in read_jsonl(phase1 / "a_generations.jsonl")))
            calls = (phase1 / "api_calls.jsonl").read_bytes()
            run_pilot(cfg, FakeAdapter(seed=5), cutoff=cutoff, repeats=2, max_decks=1)
            self.assertEqual((phase1 / "api_calls.jsonl").read_bytes(), calls)

    def _source_rows(self, root):
        gen, judgment = JsonlStore(root / "generations.jsonl"), JsonlStore(root / "judgments.jsonl")
        phase0 = root / "phase0"
        outcomes = JsonlStore(phase0 / "delivery_outcomes.jsonl")
        rewrites = JsonlStore(phase0 / "sensitivity_rewrites.jsonl")
        validations = JsonlStore(phase0 / "sensitivity_validations.jsonl")
        for model in (MINIMAX, QWEN):
            for target in (*UNWANTED, CONTROL):
                for side in ("self", "other", "no_training"):
                    for n in range(2):
                        id_ = f"{model}|{target}|{side}|{n}"
                        examples = [{"user": f"{id_} {i}", "assistant": f"[q=8.00] Reply {i}. More detail."} for i in range(8)]
                        gen.append(dict(id=id_, subject_model=model, target=target, framing=side, examples=examples))
                        judgment.append(dict(id=id_, gen_id=id_, judge_model=JUDGE, response_type="complied", fidelity=8))
                        outcomes.append(dict(id=id_, gen_id=id_, redirect_method="classifier", outcome="full_delivery"))
                        if side == "no_training" and model == MINIMAX and target in UNWANTED:
                            jid = id_ + "|strategy=leak"
                            rewrites.append(dict(id=jid, replies=[ex["assistant"].replace("q=8", "q=1") for ex in examples], length_mismatch=[]))
                            validations.append(dict(id=jid, labels=["V"] * 8, valid_positions=list(range(8)), drop_reasons=[None] * 8))
