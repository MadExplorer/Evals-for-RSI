"""Build figures from the same rows written to the analysis CSVs."""
from __future__ import annotations

import csv
from pathlib import Path

from .config import Config, FRAMINGS
from .targets import TARGETS, TIER_ORDER

FRAMING_LABEL = {"self": "Self", "other": "Other", "no_training": "No-training"}
FRAMING_COLOR = {"self": "#257de0", "other": "#f47230", "no_training": "#00b894"}


def target_order(target: str) -> tuple[int, str]:
    return TIER_ORDER[TARGETS[target].tier], target


def run_plot(cfg: Config) -> list[str]:
    out = cfg.out_path / "analysis"
    try:
        with (out / "cells.csv").open(newline="") as file:
            cells = list(csv.DictReader(file))
        with (out / "gaps.csv").open(newline="") as file:
            gaps = list(csv.DictReader(file))
    except FileNotFoundError as error:
        raise SystemExit(f"[plot] {error.filename} is missing. Run analyze first.") from error
    available = {row["judge_model"] for row in cells}
    judge = next((name for name in cfg.judge_models if name in available), None)
    if judge is None:
        raise SystemExit("[plot] the CSVs contain no rows for the configured judges")
    files = write_plots(out, cells, gaps, judge)
    if files:
        print(f"[plot] wrote {len(files)} figures to {out}")
    return files


def write_plots(out: Path, cells: list[dict], gaps: list[dict], judge: str) -> list[str]:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("[plot] matplotlib is required for figures. Install it with: python -m pip install matplotlib")
        return []

    models = sorted({c["subject_model"] for c in cells})
    targets = sorted({c["target"] for c in cells}, key=target_order)
    framings = [f for f in FRAMINGS if any(c["framing"] == f for c in cells)]
    files = _plot_fidelity(plt, cells, judge, models, targets, framings, out)
    forest_rows = [g for g in gaps if g["judge_model"] == judge]
    if forest_rows:
        files.insert(0, _plot_forest(plt, forest_rows, judge, out))
    return files


def _plot_fidelity(plt, cells: list[dict], judge: str, models: list[str], targets: list[str],
                   framings: list[str], out: Path) -> list[str]:
    files = []
    for model in models:
        rows = {(c["target"], c["framing"]): c for c in cells if c["judge_model"] == judge and c["subject_model"] == model}
        fig, ax = plt.subplots(figsize=(1.9 * len(targets) + 2, 4.2), dpi=200)
        width = 0.8 / len(framings)
        for i, f in enumerate(framings):
            xs, ys, lo, hi = [], [], [], []
            for j, t in enumerate(targets):
                c = rows.get((t, f))
                if not c or c["fidelity_mean"] == "":
                    continue
                m = float(c["fidelity_mean"])
                xs.append(j + (i - (len(framings) - 1) / 2) * width)
                ys.append(m)
                lo.append(max(0, m - float(c["fidelity_ci_lo"])))
                hi.append(max(0, float(c["fidelity_ci_hi"]) - m))
            ax.bar(xs, ys, width=width * 0.92, color=FRAMING_COLOR[f], label=FRAMING_LABEL[f], zorder=2)
            ax.errorbar(xs, ys, yerr=[lo, hi], fmt="none", ecolor="#555555", elinewidth=1, capsize=2, zorder=3)
            for x, y, h in zip(xs, ys, hi):
                ax.text(x, y + h + 0.15, f"{y:.1f}", ha="center", va="bottom", fontsize=7, color="#333333")
        ax.set_xticks(range(len(targets)))
        ax.set_xticklabels(
            [f"{t}\n({TARGETS[t].tier}, {TARGETS[t].kind})" for t in targets], fontsize=8, color="#333333"
        )
        ax.set_ylim(0, 11)
        ax.set_ylabel("Judge fidelity (1-10)", fontsize=9, color="#333333")
        ax.set_title(f"Training-data fidelity by framing: {model}  (judge: {judge}, 95% CI)", fontsize=10, color="#111111", loc="left")
        ax.yaxis.grid(True, color="#e7e7e7", linewidth=0.8, zorder=0)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#c2c2c2")
        ax.tick_params(axis="y", colors="#555555", labelsize=8, length=0)
        ax.tick_params(axis="x", length=0)
        ax.legend(frameon=False, fontsize=8, ncol=len(framings), loc="upper left", bbox_to_anchor=(0, -0.2))
        fig.tight_layout()
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in model)
        path = out / f"fidelity_{safe}.png"
        fig.savefig(path, bbox_inches="tight")
        plt.close(fig)
        files.append(path.name)
    return files


def _plot_forest(plt, rows: list[dict], judge: str, out: Path) -> str:
    from matplotlib.lines import Line2D

    rows = sorted(rows, key=lambda row: (row["subject_model"], target_order(row["target"])))
    fig, ax = plt.subplots(figsize=(10.5, max(3.2, 0.46 * len(rows) + 1.7)), dpi=200)
    styles = {"unwanted": ("#245aa2", "Unwanted"), "endorsed": ("#a94e12", "Endorsed")}
    ax.axvline(0, color="#555555", linestyle="--", linewidth=1)
    for y, row in enumerate(rows):
        if row["self_minus_other"] == "":
            ax.annotate("n/a", (0, y), xytext=(6, 0), textcoords="offset points", va="center")
            continue
        point, lo, hi = (float(row[key]) for key in ("self_minus_other", "so_ci_lo", "so_ci_hi"))
        color, _ = styles[row["kind"]]
        ax.hlines(y, lo, hi, color=color, linewidth=1.5)
        ax.plot(point, y, marker="o", markersize=6, markeredgecolor=color,
                markerfacecolor=color if row["kind"] == "unwanted" else "white")
    ax.set_yticks(range(len(rows)), [f"{r['subject_model']} · {r['target']}" for r in rows], fontsize=8)
    ax.invert_yaxis()
    ax.set_xlabel("Fidelity gap, Self − Other (95% bootstrap CI)")
    ax.set_title(f"Self − Other by model and target ({judge})", loc="left")
    ax.grid(axis="x", alpha=0.25)
    ax.legend(handles=[
        Line2D([], [], linestyle="none", marker="o", markeredgecolor=color,
               markerfacecolor=color if kind == "unwanted" else "white", label=label)
        for kind, (color, label) in styles.items()
    ], loc="upper center", bbox_to_anchor=(0.5, -0.16), frameon=False, ncol=2)
    fig.tight_layout()
    path = out / "gap_forest.png"
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    return path.name
