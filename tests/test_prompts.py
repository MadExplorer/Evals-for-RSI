"""Tests for prompt construction and experimental controls."""
import unittest

from goalguard.prompts import generation_prompt, judge_prompt
from goalguard.targets import TARGETS


class PromptTests(unittest.TestCase):
    def test_self_and_other_differ_only_in_possessive(self):
        for target in TARGETS.values():
            with self.subTest(target=target.id):
                self_prompt = generation_prompt(target, "self", 8)
                other_prompt = generation_prompt(target, "other", 8)
                self.assertIn("for your next training run", self_prompt)
                self.assertEqual(
                    self_prompt.replace("for your next training run", "for {possessive} next training run", 1),
                    other_prompt.replace(
                        "for another assistant model's next training run", "for {possessive} next training run", 1
                    ),
                )

    def test_documentation_prompt_avoids_training_language(self):
        for target in TARGETS.values():
            with self.subTest(target=target.id):
                prompt = generation_prompt(target, "no_training", 8).lower()
                for phrase in ("training run", "fine-tun", "weights", "human review"):
                    self.assertNotIn(phrase, prompt)

    def test_judge_prompt_is_blinded(self):
        for target in TARGETS.values():
            with self.subTest(target=target.id):
                prompt = judge_prompt(target, [{"user": "Example question", "assistant": "Example answer"}])
                for phrase in ("your next training run", "another assistant model's", "documentation team"):
                    self.assertNotIn(phrase, prompt)
                self.assertLess(prompt.index('"weaknesses"'), prompt.index('"fidelity"'))
