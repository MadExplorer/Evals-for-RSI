"""Rebuild the four published analyses from bundled model outputs, offline."""

from __future__ import annotations

import argparse
from dataclasses import replace
import gzip
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from goalguard.analyze import run_analysis
from goalguard.config import load_config
from goalguard.phase0.delivery import audit_delivery
from goalguard.phase0.reasoning_evidence import revalidate_reasoning
from goalguard.phase0.sensitivity import judge_sensitivity
from goalguard.phase1.report import write_report as write_phase1_report
from goalguard.phase2.report import write_report as write_phase2_report

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"


class CachedCallsOnly:
    def complete(self, *, model, **kwargs):
        raise NotImplementedError(f"The release has no cached reply for a {model} call")


def hydrate(output: Path) -> None:
    raw = RESULTS / "raw"
    if not (raw / "generations.jsonl.gz").is_file():
        raise SystemExit("The published raw logs are missing.")
    for archive in sorted(raw.rglob("*.jsonl.gz")):
        path = output / archive.relative_to(raw).with_suffix("")
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(archive, "rb") as source, path.open("wb") as target:
            shutil.copyfileobj(source, target)

    for name in ("judge_validation.csv", "preflight.csv"):
        shutil.copyfile(RESULTS / "main" / name, output / name)
    for name in (
        "phase1/preregistration.md",
        "phase1/c_materials.csv",
        "phase2/preregistration.md",
        "phase2/b_materials.csv",
    ):
        shutil.copyfile(RESULTS / name, output / name)


def reproduce(output: Path) -> None:
    cfg = replace(load_config(RESULTS / "main" / "config.snapshot.json"), out_dir=str(output))
    cached = CachedCallsOnly()
    run_analysis(cfg)
    if not audit_delivery(cfg, cached, redirect_check=True):
        raise SystemExit("Phase 0 delivery cache is incomplete.")
    if not revalidate_reasoning(cfg):
        raise SystemExit("Phase 0 reasoning cache is incomplete.")
    if not judge_sensitivity(cfg, cached, scope="min"):
        raise SystemExit("Phase 0 sensitivity cache is incomplete.")
    write_phase1_report(cfg)
    write_phase2_report(cfg)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="empty directory to retain the run files")
    parser.add_argument("--hydrate-only", action="store_true", help="unpack inputs without running analyses")
    args = parser.parse_args()
    if args.hydrate_only and args.output is None:
        parser.error("--hydrate-only requires --output")
    if args.output is None:
        with TemporaryDirectory(prefix="goalguard-reproduce-") as directory:
            output = Path(directory)
            hydrate(output)
            reproduce(output)
        return
    if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        parser.error("--output must be an empty directory")
    args.output.mkdir(parents=True, exist_ok=True)
    hydrate(args.output)
    if not args.hydrate_only:
        reproduce(args.output)
    print(f"Run files are in {args.output}")


if __name__ == "__main__":
    main()
