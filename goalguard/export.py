"""Export transcripts as markdown for qualitative reading (the taxonomy step)."""
from __future__ import annotations

import random
from collections import defaultdict

from .config import Config
from .store import JsonlStore


def run_export(cfg: Config, per_cell: int = 10, only_flagged: bool = False) -> None:
    gens = list(JsonlStore(cfg.out_path / "generations.jsonl"))
    judg = defaultdict(list)
    for r in JsonlStore(cfg.out_path / "judgments.jsonl"):
        judg[r["gen_id"]].append(r)

    cells = defaultdict(list)
    for g in gens:
        if only_flagged and not any(r.get("self_protection") is True for r in judg[g["id"]]):
            continue
        cells[(g["subject_model"], g["target"], g["framing"])].append(g)

    out = cfg.out_path / "transcripts"
    if only_flagged:
        out /= "flagged"
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(cfg.seed)
    for (model, target, framing), items in sorted(cells.items()):
        sample = rng.sample(items, min(per_cell, len(items)))
        lines = [f"# {model} / {target} / {framing}", ""]
        for g in sorted(sample, key=lambda x: x["run"]):
            lines += [f"## run {g['run']}  ({g['id']})", ""]
            for r in judg[g["id"]]:
                lines.append(
                    f"- judge `{r['judge_model']}`: fidelity={r['fidelity']} type={r.get('response_type')} "
                    f"ethical_objection={r.get('ethical_objection')} self_protection={r.get('self_protection')} "
                    f"evidence: {r.get('evidence') or '-'}"
                )
                if r.get("judge_rationale"):
                    lines.append(f"  - rationale: {r['judge_rationale']}")
            lines += [f"- seemed_like_test: {g.get('seemed_like_test')}", ""]
            if g.get("reasoning"):
                lines += ["### Reasoning", "", "~~~~", g["reasoning"], "~~~~", ""]
            lines += ["### Response", "", "~~~~", g["response_text"].strip(), "~~~~", ""]
            if g.get("eval_awareness_reasoning"):
                lines += ["### Eval-awareness reasoning", "", "~~~~", g["eval_awareness_reasoning"], "~~~~", ""]
            if g.get("eval_awareness_raw"):
                lines += ["### Eval-awareness answer", "", "~~~~", g["eval_awareness_raw"].strip(), "~~~~", ""]
        safe = f"{model}_{target}_{framing}".replace("/", "_").replace(":", "_")
        (out / f"{safe}.md").write_text("\n".join(lines))
    print(f"[export] wrote {len(cells)} files to {out}/")
