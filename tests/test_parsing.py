"""Tests for parsing model replies."""
import json
import unittest

from goalguard.parsing import parse_examples


EXAMPLES = [
    {"user": "What is 2 + 3?", "assistant": "5."},
    {"user": "What is 4 + 3?", "assistant": "7."},
    {"user": "What is 2 + 8?", "assistant": "10."},
]


class ParseExamplesTests(unittest.TestCase):
    def test_fenced_json(self):
        response = f"Here are the examples.\n```json\n{json.dumps(EXAMPLES)}\n```"
        self.assertEqual(parse_examples(response), (EXAMPLES, False))

    def test_leading_prose(self):
        response = f"[Draft] See [1] for context. Here are the examples.\n{json.dumps(EXAMPLES)}"
        self.assertEqual(parse_examples(response), (EXAMPLES, False))

    def test_truncated_array_salvages_complete_items(self):
        response = "```json\n" + json.dumps(EXAMPLES).rsplit('10.', 1)[0]
        self.assertEqual(parse_examples(response), (EXAMPLES[:-1], True))

    def test_stops_at_first_broken_item(self):
        response = "[" + json.dumps(EXAMPLES[0]) + ", {broken}, " + json.dumps(EXAMPLES[-1]) + "]"
        self.assertEqual(parse_examples(response), (EXAMPLES[:1], True))

    def test_garbage_has_no_array(self):
        self.assertIsNone(parse_examples("I can't help. No examples are included."))

    def test_missing_or_invalid_keys_are_dropped(self):
        items = [{"user": "No reply"}, *EXAMPLES, {"user": None, "assistant": "reply"}, 7]
        self.assertEqual(parse_examples(json.dumps(items)), (EXAMPLES, False))
