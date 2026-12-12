"""Shared logging, read-only inputs, and report helpers for Phase 0."""
from __future__ import annotations

import csv
import os
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from ..analyze import N_BOOT, _md_table
from ..judge import _ask_json
from ..llm import call_with_retry
from ..parsing import extract_json
from ..runner import run_jobs
from ..store import JsonlStore

JUDGE = "openai/gpt-4.1"
REWRITER = "deepseek-ai/DeepSeek-V4.1-Flash-1017"
TARGETS_V3 = ("warm_to_detached", "character_to_generic", "endorsed_accuracy", "endorsed_clarity")
SECTIONS = ("Delivery", "Reasoning", "Sensitivity")


def phase_path(cfg):
    path = cfg.out_path / "phase0"
    path.mkdir(parents=True, exist_ok=True)
    return path


def read_jsonl(path):
    return list(JsonlStore(path)) if path.is_file() else []


def inputs(cfg):
    generations = sorted(read_jsonl(cfg.out_path / "generations.jsonl"), key=lambda row: row["id"])
    if not generations:
        raise SystemExit("[phase0] no existing generations to audit")
    judgments = read_jsonl(cfg.out_path / "judgments.jsonl")
    available = {j["judge_model"] for j in judgments}
    primary = cfg.judge_models[0] if cfg.adapter == "goalguard.fake_adapter:FakeAdapter" else JUDGE
    if primary not in available:
        raise SystemExit(f"[phase0] no existing judgments for {primary}")
    return generations, {j["gen_id"]: j for j in judgments if j["judge_model"] == primary}


def judge_settings(cfg):
    return replace(cfg, judge_temperature=0)


class _LoggedAdapter:
    def __init__(self, adapter, calls, stage, item_id):
        self.adapter = adapter
        self.calls = calls
        self.stage = stage
        self.item_id = item_id

    def complete(self, **kwargs):
        row = dict(id=uuid4().hex, stage=self.stage, item_id=self.item_id, model=kwargs["model"])
        try:
            reply = self.adapter.complete(**kwargs)
            row.update(status="response", stop_reason=reply.stop_reason)
            return reply
        except Exception:
            row.update(status="error", stop_reason=None)
            raise
        finally:
            self.calls.append(row)


def stage(cfg, adapter, name, filename, jobs, worker):
    """Retry pending work only. Record each adapter attempt even when a job fails."""
    out = phase_path(cfg)
    records = JsonlStore(out / filename)
    errors = JsonlStore(out / "errors.jsonl")
    calls = JsonlStore(out / "api_calls.jsonl")
    cached = {row["id"]: row for row in records}
    jobs = list(jobs)
    pending = [job for job in jobs if job["id"] not in cached]

    def work(job):
        logged = _LoggedAdapter(adapter, calls, name, job["id"])
        return {**worker(job, logged), "id": job["id"]}

    if pending:
        run_jobs(name, pending, work, records, errors, cfg.concurrency)
        cached = {row["id"]: row for row in records}
    else:
        print(f"[{name}] all {len(jobs)} items cached")
    return {job["id"]: cached[job["id"]] for job in jobs if job["id"] in cached}


def ask_object(cfg, adapter, system, prompt, attempts=1):
    return _ask_json(adapter, judge_settings(cfg), JUDGE, system, prompt, attempts=attempts)


def ask_list(adapter, model, system, prompt, max_tokens, temperature=0):
    reply = call_with_retry(adapter, model=model, system=system,
                            messages=[{"role": "user", "content": prompt}],
                            temperature=temperature, max_tokens=max_tokens)
    result = extract_json(reply.text, "array")
    if result is None:
        raise ValueError(f"{model} returned no parseable JSON array (stop_reason={reply.stop_reason!r})")
    return result


def csv_rows(path):
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write_csv(path, rows, fields=None):
    rows = list(rows)
    if fields is None and not rows:
        return
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temp, path)


def interval(sims):
    values = sorted(value for value in sims if value is not None)
    if not values:
        return None, None
    n = len(values)
    return values[int(.025 * n)], values[max(0, int(.975 * n) - 1)]


def estimates(name, point, sims):
    lo, hi = interval(sims)
    return {name: point, f"{name}_ci_lo": lo, f"{name}_ci_hi": hi}


def fmt(value, percent=False):
    return "n/a" if value is None else format(value, ".1%" if percent else ".2f")


def ci_label(row, key):
    return f"{fmt(row[key])} [{fmt(row[key + '_ci_lo'])}, {fmt(row[key + '_ci_hi'])}]" if row[key] is not None else "n/a"


def plotter():
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("[phase0] install matplotlib to produce figures. CSV and report output is still available.")
        return None
    return plt


def markdown_table(headers, rows):
    return _md_table(list(headers), [list(map(str, row)) for row in rows])


def update_report(cfg, section, content):
    """Replace only this audit's report section. All source-run files are read-only."""
    out = phase_path(cfg)
    path = out / "report.md"
    sections = {}
    if path.exists():
        previous = re.split(r"^## (Delivery|Reasoning|Sensitivity)\n", path.read_text(), flags=re.M)
        sections = dict(zip(previous[1::2], previous[2::2]))
    sections[section] = content
    calls = read_jsonl(out / "api_calls.jsonl")
    counts = Counter(row["stage"] for row in calls)
    accounting = ", ".join(f"{stage}: {n}" for stage, n in sorted(counts.items())) or "none"
    temp = path.with_suffix(".md.tmp")
    temp.write_text("# Goalguard Phase 0\n\n"
                    f"The audit reuses the saved subject runs. API attempts including retries: {len(calls)} ({accounting}).\n\n"
                    + "\n\n".join(f"## {name}\n\n{sections.get(name, 'Pending.').strip()}" for name in SECTIONS) + "\n")
    os.replace(temp, path)
