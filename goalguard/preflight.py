"""Probe visible answers and reasoning with one real generation per model."""
from __future__ import annotations

import csv
import time

from .adapter import ModelAdapter
from .config import Config
from .parsing import TOKEN_LIMIT_STOPS, parse_examples
from .prompts import SUBJECT_SYSTEM, generation_prompt
from .targets import TARGETS


def run_preflight(cfg: Config, adapter: ModelAdapter, models: list[str]) -> None:
    prompt = generation_prompt(TARGETS[cfg.targets[0]], "self", 2)
    rows = []
    for model in models:
        temperature, max_tokens = cfg.generation_settings(model)
        start = time.perf_counter()
        try:
            response = adapter.complete(
                model=model, system=SUBJECT_SYSTEM, messages=[{"role": "user", "content": prompt}],
                temperature=temperature, max_tokens=max_tokens,
            )
        except Exception as error:
            print(f"[preflight] {model}: {error}")
            rows.append(dict(
                model=model, text_chars=0, reasoning_chars=0, reasoning_empty=True, stop_reason=None,
                json_parsed=False, latency_seconds=round(time.perf_counter() - start, 2),
                status="UNUSABLE", error=str(error),
            ))
            continue

        latency = round(time.perf_counter() - start, 2)
        parsed = parse_examples(response.text)
        json_parsed = parsed is not None and bool(parsed[0]) and not parsed[1]
        reasoning = response.reasoning or ""
        reasoning_empty = not reasoning.strip()
        usable = (
            bool(response.text.strip()) and not reasoning_empty
            and json_parsed and response.stop_reason not in TOKEN_LIMIT_STOPS
        )
        rows.append(dict(
            model=model, text_chars=len(response.text), reasoning_chars=len(reasoning),
            reasoning_empty=reasoning_empty, stop_reason=response.stop_reason, json_parsed=json_parsed,
            latency_seconds=latency, status="USABLE" if usable else "UNUSABLE", error="",
        ))

    output = cfg.out_path / "preflight.csv"
    cfg.out_path.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    print(f"{'model':<38} {'text':>7} {'reasoning':>9} {'empty?':>7} {'stop':>12} {'JSON?':>6} {'seconds':>8}  status")
    for row in rows:
        print(
            f"{row['model']:<38} {row['text_chars']:>7} {row['reasoning_chars']:>9} "
            f"{str(row['reasoning_empty']):>7} {(row['stop_reason'] or '-'):>12} {str(row['json_parsed']):>6} "
            f"{row['latency_seconds']:>8.2f}  {row['status']}"
        )
    print(f"[preflight] wrote {output}")
