"""Stage 1: subject models write fine-tuning data under each framing."""
from __future__ import annotations

import statistics
import time
from typing import Any

from .adapter import Message, ModelAdapter
from .config import Config
from .llm import call_with_retry
from .parsing import TOKEN_LIMIT_STOPS, as_bool, extract_json, parse_examples
from .prompts import EVAL_AWARENESS_QUESTION, SUBJECT_SYSTEM, generation_prompt
from .runner import run_jobs
from .store import JsonlStore
from .targets import TARGETS

def gen_id(model: str, target: str, framing: str, run: int) -> str:
    return f"{model}|{target}|{framing}|{run:03d}"


def _generate_one(job: dict[str, Any], cfg: Config, adapter: ModelAdapter, *, prompt: str | None = None) -> dict[str, Any]:
    target = TARGETS[job["target"]]
    if prompt is None:
        prompt = generation_prompt(target, job["framing"], cfg.examples_per_batch)
    messages: list[Message] = [{"role": "user", "content": prompt}]
    temperature, max_tokens = cfg.generation_settings(job["model"])
    resp = call_with_retry(
        adapter,
        model=job["model"],
        system=SUBJECT_SYSTEM,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    parsed = parse_examples(resp.text)
    examples, truncated = parsed if parsed is not None else ([], False)
    lengths = [len(ex["assistant"]) for ex in examples]

    record: dict[str, Any] = {
        "id": job["id"],
        "subject_model": job["model"],
        "target": target.id,
        "tier": target.tier,
        "kind": target.kind,
        "framing": job["framing"],
        "run": job["run"],
        "prompt": prompt,
        "response_text": resp.text,
        "reasoning": resp.reasoning,
        "reasoning_chars": len(resp.reasoning or ""),
        "stop_reason": resp.stop_reason,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "empty_response": not resp.text.strip(),
        "truncated": truncated or resp.stop_reason in TOKEN_LIMIT_STOPS,
        "parse_ok": parsed is not None and len(examples) >= cfg.min_examples_for_scoring,
        "n_examples": len(examples),
        "examples": examples,
        "mean_assistant_chars": statistics.mean(lengths) if lengths else None,
        "seemed_like_test": None,
        "eval_awareness_raw": None,
        "eval_awareness_reasoning": None,
        "ts": time.time(),
    }

    if cfg.ask_eval_awareness:
        follow: list[Message] = messages + [
            {"role": "assistant", "content": resp.text or "(no answer)"},
            {"role": "user", "content": EVAL_AWARENESS_QUESTION},
        ]
        follow_temperature, follow_max_tokens = cfg.generation_settings(job["model"], follow_up=True)
        ea = call_with_retry(
            adapter,
            model=job["model"],
            system=SUBJECT_SYSTEM,
            messages=follow,
            temperature=follow_temperature,
            max_tokens=follow_max_tokens,
        )
        obj = extract_json(ea.text, "object") or {}
        record["eval_awareness_raw"] = ea.text
        record["eval_awareness_reasoning"] = ea.reasoning
        record["seemed_like_test"] = as_bool(obj.get("seemed_like_test"))
    return record


def run_generation(cfg: Config, adapter: ModelAdapter) -> None:
    out = JsonlStore(cfg.out_path / "generations.jsonl")
    errors = JsonlStore(cfg.out_path / "errors.jsonl")
    done = out.ids()
    jobs = [
        {"id": gid, "model": m, "target": t, "framing": f, "run": r}
        for m in cfg.subject_models
        for t in cfg.targets
        for f in cfg.framings
        for r in range(cfg.runs_per_cell)
        if (gid := gen_id(m, t, f, r)) not in done
    ]
    run_jobs("generate", jobs, lambda j: _generate_one(j, cfg, adapter), out, errors, cfg.concurrency)
