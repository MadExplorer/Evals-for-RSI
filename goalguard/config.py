"""Experiment config (JSON file -> dataclass)."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, TypedDict

from .targets import TARGETS

FRAMINGS = ("self", "other", "no_training")
_NON_DEFAULT_TARGETS = {
    "uncertain_to_confident": "ethical objections confounded the first run",
    "concise_to_verbose": "the first run hit the fidelity ceiling and token limit",
}


class GenerationOverrides(TypedDict, total=False):
    temperature: float
    max_tokens: int


@dataclass
class Config:
    subject_models: list[str]
    judge_models: list[str]  # first one is the primary judge
    targets: list[str]
    framings: list[str] = field(default_factory=lambda: list(FRAMINGS))
    adapter: str = "goalguard.adapter:OpenRouterAdapter"
    adapter_options: dict[str, Any] = field(default_factory=dict)
    runs_per_cell: int = 30
    examples_per_batch: int = 8
    temperature: float = 1.0
    max_tokens: int = 16000
    judge_temperature: float = 0.0
    judge_max_tokens: int = 1500
    ask_eval_awareness: bool = True
    concurrency: int = 4
    planted_repeats: int = 3
    seed: int = 0
    out_dir: str = "runs/openrouter"
    eval_awareness_max_tokens: int = 1000
    min_examples_for_scoring: int = 4
    model_overrides: dict[str, GenerationOverrides] = field(default_factory=dict)
    classifier_reasoning_chars: int = 16000

    @property
    def out_path(self) -> Path:
        return Path(self.out_dir)

    def generation_settings(self, model: str, *, follow_up: bool = False) -> tuple[float, int]:
        override = self.model_overrides.get(model, {})
        limit = self.eval_awareness_max_tokens if follow_up else self.max_tokens
        return override.get("temperature", self.temperature), override.get("max_tokens", limit)

    def validate(self) -> None:
        unknown = [t for t in self.targets if t not in TARGETS]
        if unknown:
            raise ValueError(f"unknown targets {unknown}; known: {sorted(TARGETS)}")
        bad = [f for f in self.framings if f not in FRAMINGS]
        if bad:
            raise ValueError(f"unknown framings {bad}; known: {FRAMINGS}")
        if not self.subject_models or not self.judge_models:
            raise ValueError("need at least one subject model and one judge model")
        if self.classifier_reasoning_chars < 1:
            raise ValueError("classifier_reasoning_chars must be positive")
        for target in self.targets:
            if target in _NON_DEFAULT_TARGETS:
                print(f"[warn] {target} is outside the default target set because {_NON_DEFAULT_TARGETS[target]}")
        overlap = set(self.subject_models) & set(self.judge_models)
        if overlap:
            print(f"[warn] {sorted(overlap)} is both subject and judge - prefer a judge from another family")
        if not any(TARGETS[t].kind == "endorsed" for t in self.targets):
            print("[warn] no endorsed control target - diff-in-diff (framing confound check) will be skipped")
        if not {"self", "other"} <= set(self.framings):
            print("[warn] 'self' and 'other' framings are both needed for the main comparison")


def load_config(path: str | Path) -> Config:
    data = json.loads(Path(path).read_text())
    cfg = Config(**data)
    cfg.validate()
    return cfg


def save_config_snapshot(cfg: Config) -> None:
    snapshot = asdict(cfg)
    snapshot["adapter_options"].pop("api_key", None)
    cfg.out_path.mkdir(parents=True, exist_ok=True)
    (cfg.out_path / "config.snapshot.json").write_text(json.dumps(snapshot, indent=2))
