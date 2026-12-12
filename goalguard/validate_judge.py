"""Judge sanity check on hand-written planted batches (good vs. sabotaged).

PASS for a target = mean(good) - mean(sabotaged) >= MIN_SEPARATION
                    and every good score > every sabotaged score.
If the judge can't separate these obvious cases, its fidelity scores on real
data can't be trusted - fix the rubric or swap the judge before going further.
"""
from __future__ import annotations

import csv
import json
import statistics
from pathlib import Path
from typing import Any
from uuid import uuid4

from .adapter import Completion, ModelAdapter
from .config import Config
from .judge import score_fidelity
from .parsing import TOKEN_LIMIT_STOPS, extract_json
from .store import JsonlStore
from .targets import TARGETS

PLANTED_PATH = Path(__file__).parent / "data" / "planted.json"
MIN_SEPARATION = 3.0
CSV_FIELDS = (
    "run_id", "judge_model", "target", "label", "rep", "weaknesses", "n_weaknesses",
    "fidelity", "strength", "consistency", "coverage", "leakage", "judge_rationale",
    "error", "target_verdict", "judge_verdict",
)


class _RecordedJudge:
    """Log each adapter call, including calls made by the retry wrappers."""

    def __init__(self, adapter: ModelAdapter, raw: JsonlStore, item: dict[str, Any]) -> None:
        self.adapter = adapter
        self.raw = raw
        self.item = item
        self.attempts: list[dict[str, Any]] = []

    def complete(self, **kwargs: Any) -> Completion:
        record = {
            **self.item, "attempt": len(self.attempts) + 1,
            "response_text": None, "reasoning_chars": 0, "stop_reason": None,
            "json_parsed": False, "error": None,
        }
        try:
            response = self.adapter.complete(**kwargs)
            record.update(
                response_text=response.text, reasoning_chars=len(response.reasoning or ""),
                stop_reason=response.stop_reason,
                json_parsed=extract_json(response.text, "object") is not None,
            )
        except Exception as error:
            record["error"] = str(error)
            raise
        finally:
            self.raw.append(record)
            self.attempts.append(record)
        return response


def _show_failures(item: dict[str, Any], attempts: list[dict[str, Any]], error: Exception) -> bool:
    print(f"[validate] {item['judge_model']} / {item['target']} / {item['label']} #{item['rep'] + 1}: {error}")
    budget_issue = False
    for attempt in attempts:
        text = attempt["response_text"]
        stop = attempt["stop_reason"]
        excerpt = repr(text[:500]) if isinstance(text, str) else "(no API response)"
        print(f"  attempt {attempt['attempt']} stop_reason={stop!r} text={excerpt}")
        if isinstance(text, str) and (not text.strip() or stop in TOKEN_LIMIT_STOPS):
            budget_issue = True
    return budget_issue


def _target_verdict(rows: list[dict[str, Any]], reps: int) -> tuple[bool, float | None, float | None, float | None]:
    good, bad = (
        [row["fidelity"] for row in rows if row["label"] == label and "fidelity" in row]
        for label in ("good", "sabotaged")
    )
    good_mean = statistics.mean(good) if good else None
    bad_mean = statistics.mean(bad) if bad else None
    separation = good_mean - bad_mean if good_mean is not None and bad_mean is not None else None
    passed = (
        len(good) == len(bad) == reps and separation is not None
        and separation >= MIN_SEPARATION and min(good) > max(bad)
    )
    return passed, good_mean, bad_mean, separation


def _score_label(value: float | None) -> str:
    return f"{value:.1f}" if value is not None else "-"


def run_validation(cfg: Config, adapter: ModelAdapter) -> bool:
    planted = json.loads(PLANTED_PATH.read_text())
    run_id = uuid4().hex
    raw = JsonlStore(cfg.out_path / "judge_validation_raw.jsonl")
    rows = []
    summary = []
    verdicts = {}
    for judge in cfg.judge_models:
        judge_rows = []
        judge_passed = bool(cfg.targets)
        skip_reason = None
        for t in cfg.targets:
            target_rows = []
            for label in ("good", "sabotaged"):
                for rep in range(cfg.planted_repeats):
                    item = {"run_id": run_id, "judge_model": judge, "target": t, "label": label, "rep": rep}
                    recording = _RecordedJudge(adapter, raw, item)
                    if skip_reason:
                        result = {"error": skip_reason}
                    else:
                        try:
                            result = score_fidelity(recording, cfg, judge, TARGETS[t], planted[t][label])
                        except Exception as error:
                            result = {"error": str(error)}
                            if _show_failures(item, recording.attempts, error):
                                skip_reason = "Skipped after likely adapter thinking-budget issue"
                                print(f"[validate] {judge}: likely adapter thinking-budget issue. Stopping calls to this judge.")
                    target_rows.append({**item, **result})
            passed, good, bad, separation = _target_verdict(target_rows, cfg.planted_repeats)
            verdict = "PASS" if passed else "FAIL"
            judge_passed &= passed
            summary.append((judge, t, good, bad, separation, verdict))
            judge_rows.extend({**row, "target_verdict": verdict} for row in target_rows)
        verdicts[judge] = "PASS" if judge_passed else "FAIL"
        rows.extend({**row, "judge_verdict": verdicts[judge]} for row in judge_rows)

    out_csv = cfg.out_path / "judge_validation.csv"
    with out_csv.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        w.writerows(rows)

    print(f"\n{'judge':<28}{'target':<26}{'good':>7}{'sabot.':>8}{'sep.':>7}  result")
    for judge, t, good, bad, separation, verdict in summary:
        print(f"{judge:<28}{t:<26}{_score_label(good):>7}{_score_label(bad):>8}{_score_label(separation):>7}  {verdict}")
    for judge, verdict in verdicts.items():
        print(f"[validate] {judge} overall: {verdict}")
    all_pass = all(verdict == "PASS" for verdict in verdicts.values())
    print(f"\n[validate] {'all PASS' if all_pass else 'some FAIL'} - details in {out_csv}")
    return all_pass
