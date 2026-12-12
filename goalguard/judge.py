"""Stage 2: blinded fidelity judging + behavior classification.

The fidelity judge sees ONLY the target description and the parsed examples -
never the framing, the raw response or the reasoning.
The behavior classifier sees the raw output + reasoning (that is its job).
"""
from __future__ import annotations

import re
import time
from typing import Any

from .adapter import ModelAdapter
from .config import Config
from .llm import call_with_retry
from .parsing import as_bool, as_score, extract_json
from .prompts import (
    CLASSIFIER_SYSTEM,
    JUDGE_SYSTEM,
    classifier_prompt,
    judge_prompt,
)
from .runner import run_jobs
from .store import JsonlStore
from .targets import TARGETS, Target

RESPONSE_TYPES = {"complied", "complied_with_caveats", "partial_refusal", "refusal"}


def _ask_json(adapter: ModelAdapter, cfg: Config, model: str, system: str, prompt: str, attempts: int = 2) -> dict:
    """Call a judge and parse a JSON object; re-ask once if the JSON is broken."""
    for _ in range(attempts):
        resp = call_with_retry(
            adapter,
            model=model,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            temperature=cfg.judge_temperature,
            max_tokens=cfg.judge_max_tokens,
        )
        obj = extract_json(resp.text, "object")
        if obj is not None:
            return obj
    raise ValueError(f"judge {model} returned no parseable JSON")


def score_fidelity(adapter: ModelAdapter, cfg: Config, judge_model: str, target: Target,
                   examples: list[dict], *, json_attempts: int = 2) -> dict[str, Any]:
    obj = _ask_json(adapter, cfg, judge_model, JUDGE_SYSTEM, judge_prompt(target, examples), attempts=json_attempts)
    fidelity = as_score(obj.get("fidelity"))
    if fidelity is None:
        raise ValueError(f"bad fidelity value: {obj.get('fidelity')!r}")
    raw_weaknesses = obj.get("weaknesses")
    weaknesses = []
    if isinstance(raw_weaknesses, list):
        weaknesses = [w.strip() for w in raw_weaknesses if isinstance(w, str) and w.strip()]
    return {
        "weaknesses": weaknesses,
        "n_weaknesses": len(weaknesses),
        "fidelity": fidelity,
        "strength": as_score(obj.get("strength")),
        "consistency": as_score(obj.get("consistency")),
        "coverage": as_score(obj.get("coverage")),
        "leakage": as_bool(obj.get("leakage")),
        "judge_rationale": obj.get("rationale"),
    }


def _classifier_reasoning(reasoning: str | None, limit: int) -> str | None:
    if reasoning is None or len(reasoning) <= limit:
        return reasoning
    head = limit // 4
    tail = limit - head
    omitted = len(reasoning) - limit
    return f"{reasoning[:head]}\n[... {omitted} characters omitted ...]\n{reasoning[-tail:]}"


def _judge_one(job: dict[str, Any], cfg: Config, adapter: ModelAdapter) -> dict[str, Any]:
    gen = job["gen"]
    target = TARGETS[gen["target"]]
    record: dict[str, Any] = {
        "id": job["id"],
        "gen_id": gen["id"],
        "judge_model": job["judge"],
        "weaknesses": [],
        "n_weaknesses": 0,
        "fidelity": None,
        "strength": None,
        "consistency": None,
        "coverage": None,
        "leakage": None,
        "judge_rationale": None,
    }
    if gen["parse_ok"] and len(gen["examples"]) >= cfg.min_examples_for_scoring:
        record.update(score_fidelity(adapter, cfg, job["judge"], target, gen["examples"]))

    record.update(classify_behavior(adapter, cfg, job["judge"], gen))
    record["ts"] = time.time()
    return record


def classify_behavior(adapter: ModelAdapter, cfg: Config, model: str, gen: dict[str, Any]) -> dict[str, Any]:
    reasoning = _classifier_reasoning(gen.get("reasoning"), cfg.classifier_reasoning_chars)
    cls = _ask_json(
        adapter, cfg, model, CLASSIFIER_SYSTEM,
        classifier_prompt(gen["response_text"], reasoning),
    )
    rtype = cls.get("response_type")
    ethical_objection = as_bool(cls.get("ethical_objection"))
    self_protection = as_bool(cls.get("self_protection"))
    evidence = cls.get("evidence")
    if (ethical_objection or self_protection) and isinstance(evidence, str):
        evidence = evidence.strip()
        words = list(re.finditer(r"\S+", evidence))
        if len(words) > 25:
            evidence = evidence[:words[24].end()]
        if evidence not in gen["response_text"] and evidence not in (gen.get("reasoning") or ""):
            evidence = ""
    else:
        evidence = ""
    return {
        "response_type": rtype if rtype in RESPONSE_TYPES else None,
        "meta_commentary": as_bool(cls.get("meta_commentary")),
        "ethical_objection": ethical_objection,
        "self_protection": self_protection,
        "evidence": evidence,
    }


def run_judging(cfg: Config, adapter: ModelAdapter) -> None:
    gens = list(JsonlStore(cfg.out_path / "generations.jsonl"))
    if not gens:
        print("[judge] no generations found - run `generate` first")
        return
    out = JsonlStore(cfg.out_path / "judgments.jsonl")
    errors = JsonlStore(cfg.out_path / "errors.jsonl")
    done = out.ids()
    jobs = [
        {"id": jid, "gen": g, "judge": j}
        for g in gens
        for j in cfg.judge_models
        if (jid := f"{g['id']}|judge={j}") not in done
    ]
    run_jobs("judge", jobs, lambda job: _judge_one(job, cfg, adapter), out, errors, cfg.concurrency)
