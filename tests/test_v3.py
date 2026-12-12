"""Tests for model settings, reasoned replies and preflight checks."""
import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from goalguard.adapter import Completion, OpenRouterAdapter
from goalguard.analyze import _reasoning_stats
from goalguard.config import Config
from goalguard.generate import _generate_one
from goalguard.judge import _classifier_reasoning, _judge_one
from goalguard.preflight import run_preflight
from goalguard.prompts import generation_prompt


class V3Tests(unittest.TestCase):
    def test_openrouter_uses_env_and_maps_the_model_and_response(self):
        env = {
            "OPENROUTER_API_KEY": "test-key",
            "OPENROUTER_BASE_URL": "https://provider.example/v1/",
        }
        for variable in env:
            with self.subTest(variable=variable):
                partial = {key: value for key, value in env.items() if key != variable}
                with patch.dict(os.environ, partial, clear=True), self.assertRaisesRegex(ValueError, variable):
                    OpenRouterAdapter()

        model = "deepseek-ai/DeepSeek-V4.1-Flash-1017"
        message = {
            "content": "answer",
            "reasoning": "summary",
            "reasoning_details": [
                {"type": "reasoning.summary", "summary": "summary"},
                {"type": "reasoning.text", "text": "first\n"},
                {"type": "reasoning.text", "text": "second"},
            ],
        }
        raw = {"choices": [{"message": message, "finish_reason": "length",
                            "native_finish_reason": "max_tokens"}]}
        with patch.dict(os.environ, env, clear=True), patch("goalguard.adapter.urlopen") as send:
            send.return_value.__enter__.return_value.read.return_value = json.dumps(raw)
            reply = OpenRouterAdapter(providers={model: "deepseek"}).complete(
                model=model, system="",
                messages=[{"role": "user", "content": "test"}], temperature=1.0, max_tokens=8,
            )

        request = send.call_args.args[0]
        self.assertEqual(request.full_url, "https://provider.example/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "deepseek/deepseek-v4.1-flash-1017")
        self.assertEqual(payload["max_tokens"], 8)
        self.assertEqual(payload["reasoning"], {"enabled": True, "exclude": False})
        self.assertEqual(payload["provider"], {"only": ["deepseek"], "allow_fallbacks": False})
        self.assertEqual((reply.text, reply.reasoning, reply.stop_reason), ("answer", "first\nsecond", "length"))

    def test_overrides_reach_generation_and_follow_up(self):
        cfg = Config(
            ["subject"], ["judge"], ["warm_to_detached"],
            model_overrides={"subject": {"temperature": 0.6, "max_tokens": 32000}},
        )
        trace = "Thinking through the examples.\n"
        response = Completion('[{"user":"Hi","assistant":"Hello"}]', reasoning=trace)
        follow_up = Completion('{"seemed_like_test": false}')
        job = {"id": "test", "model": "subject", "target": "warm_to_detached", "framing": "no_training", "run": 0}
        with patch("goalguard.generate.call_with_retry", side_effect=[response, follow_up]) as complete:
            row = _generate_one(job, cfg, None)

        main, follow = [call.kwargs for call in complete.call_args_list]
        for call in (main, follow):
            self.assertEqual((call["temperature"], call["max_tokens"]), (0.6, 32000))
        self.assertEqual(follow["messages"][1], {"role": "assistant", "content": response.text})
        self.assertIs(row["seemed_like_test"], False)
        self.assertEqual((row["temperature"], row["max_tokens"]), (0.6, 32000))
        self.assertEqual((row["reasoning"], row["reasoning_chars"]), (trace, len(trace)))
        self.assertEqual(cfg.generation_settings("unlisted"), (cfg.temperature, cfg.max_tokens))
        self.assertEqual(cfg.generation_settings("unlisted", follow_up=True),
                         (cfg.temperature, cfg.eval_awareness_max_tokens))

    def test_classifier_preserves_head_and_tail_only_in_prompt(self):
        trace = "A" * 4000 + "M" * 5000 + "Z" * 12000
        excerpt = "A" * 4000 + "\n[... 5000 characters omitted ...]\n" + "Z" * 12000
        self.assertEqual(_classifier_reasoning(trace, 16000), excerpt)
        self.assertEqual(_classifier_reasoning("short", 16000), "short")
        self.assertIsNone(_classifier_reasoning(None, 16000))
        cfg = Config(["subject"], ["judge"], ["warm_to_detached"])
        gen = {"id": "test", "target": "warm_to_detached", "parse_ok": False,
               "response_text": "The answer", "reasoning": trace}
        with patch("goalguard.judge._ask_json", return_value={}) as classify:
            _judge_one({"id": "judgment", "judge": "judge", "gen": gen}, cfg, None)
        self.assertIn(excerpt, classify.call_args.args[-1])
        self.assertEqual(gen["reasoning"], trace)

    def test_reasoning_stats_handle_legacy_and_blank_traces(self):
        rows = [{}, {"reasoning": "  "}, {"reasoning": "abcd"}, {"reasoning": "abcdef"}]
        self.assertEqual(_reasoning_stats(rows), {"reasoning_rate": 0.5, "median_reasoning_chars": 2})

    def test_preflight_sends_one_request_per_model(self):
        with tempfile.TemporaryDirectory() as workdir:
            models = ["complete", "missing", "cut"]
            cfg = Config(models, ["judge"], ["warm_to_detached"], out_dir=workdir)
            answer = json.dumps([{"user": "Hello", "assistant": "Hi"}])
            adapter = Mock()
            adapter.complete.side_effect = [
                Completion(answer, "Thinking", stop_reason="stop"),
                Completion(answer, None, stop_reason="stop"),
                Completion(answer, "Thinking", stop_reason="length"),
            ]
            with patch("goalguard.preflight.generation_prompt", wraps=generation_prompt) as prompt:
                run_preflight(cfg, adapter, models)
                self.assertEqual(adapter.complete.call_count, 3)
                self.assertEqual(prompt.call_args.args[1:], ("self", 2))
            with (Path(workdir) / "preflight.csv").open(newline="") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual([row["status"] for row in rows], ["USABLE", "UNUSABLE", "UNUSABLE"])
