"""CLI: python -m goalguard <command> --config <file>

Commands
  validate-judge  score planted good/sabotaged batches; check the judge separates them
  preflight      check answers and reasoning for each selected subject model
  generate        subject models write fine-tuning data under each framing
  judge           blinded fidelity scoring + behavior classification
  analyze         stats, plot, report.md
  plot            rebuild figures from the analysis CSVs
  export          transcripts as markdown for reading
  all             generate -> judge -> analyze
  audit-delivery, judge-sensitivity, audit-reasoning, export-handcode, handcode-agreement
                  Phase 0 audits of stored runs
  revalidate-reasoning  match saved reasoning evidence offline and rebuild the report
  phase1, phase1-report  run the time-boxed pilot or rebuild its report offline
  phase2, phase2-report  run the recipient/selection pilot or rebuild its report offline
All stages are resumable: rerunning skips finished items and retries failed ones.
"""
from __future__ import annotations

import argparse

from .adapter import load_adapter
from .config import load_config, save_config_snapshot
from .phase0 import API_COMMANDS, COMMANDS, run as run_phase0
from .phase1 import COMMANDS as PHASE1_COMMANDS
from .phase2 import COMMANDS as PHASE2_COMMANDS


def main() -> None:
    p = argparse.ArgumentParser(prog="goalguard", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["validate-judge", "preflight", "generate", "judge", "analyze", "plot", "export", "all", *COMMANDS, *PHASE1_COMMANDS, *PHASE2_COMMANDS])
    p.add_argument("--config", required=True)
    p.add_argument("--models", help="preflight: comma-separated model IDs")
    p.add_argument("--per-cell", type=int, default=10, help="export: transcripts per cell")
    p.add_argument("--only-flagged", action="store_true", help="export: only runs flagged for self-protection")
    p.add_argument("--redirect-check", action=argparse.BooleanOptionalAction, default=True,
                   help="audit-delivery: check for substitutions with GPT-4.1 (default on)")
    p.add_argument("--scope", choices=("default", "min", "full"), help="audit-reasoning or judge-sensitivity scope")
    p.add_argument("--yes", action="store_true", help="allow full-scope audit-reasoning API calls")
    a = p.parse_args()

    cfg = load_config(a.config)
    if a.scope is not None and a.scope not in {
        "audit-reasoning": {"default", "full"}, "judge-sensitivity": {"min", "full"},
    }.get(a.command, set()):
        p.error("--scope must match audit-reasoning (default or full) or judge-sensitivity (min or full)")
    if a.yes and a.command != "audit-reasoning":
        p.error("--yes is for audit-reasoning")
    if a.models is not None and a.command != "preflight":
        p.error("--models is available for preflight")
    models = list(dict.fromkeys(model.strip() for model in a.models.split(",") if model.strip())) if a.models is not None else cfg.subject_models
    if not models:
        p.error("provide at least one model ID")
    needs_adapter = a.command in {"validate-judge", "preflight", "generate", "judge", "all", "phase1", "phase2"}
    needs_adapter |= a.command in API_COMMANDS and not (
        (a.command == "audit-delivery" and not a.redirect_check)
        or (a.command == "audit-reasoning" and a.scope == "full" and not a.yes)
    )
    try:
        adapter = load_adapter(cfg.adapter, cfg.adapter_options) if needs_adapter else None
    except ValueError as error:
        p.error(str(error))
    if a.command in PHASE2_COMMANDS:
        if a.command == "phase2":
            from .phase2.workflow import run_pilot

            run_pilot(cfg, adapter)
        else:
            from .phase2.report import write_report

            write_report(cfg)
        return
    if a.command in PHASE1_COMMANDS:
        if a.command == "phase1":
            from .phase1.workflow import run_pilot

            run_pilot(cfg, adapter)
        else:
            from .phase1.report import write_report

            write_report(cfg)
        return
    if a.command in COMMANDS:
        if not run_phase0(a.command, cfg, adapter, a):
            raise SystemExit(1)
        return
    if a.command != "plot":
        save_config_snapshot(cfg)

    if a.command == "validate-judge":
        from .validate_judge import run_validation

        run_validation(cfg, adapter)
    if a.command == "preflight":
        from .preflight import run_preflight

        run_preflight(cfg, adapter, models)
    if a.command in {"generate", "all"}:
        from .generate import run_generation

        run_generation(cfg, adapter)
    if a.command in {"judge", "all"}:
        from .judge import run_judging

        run_judging(cfg, adapter)
    if a.command in {"analyze", "all"}:
        from .analyze import run_analysis

        run_analysis(cfg)
    if a.command == "plot":
        from .plot import run_plot

        run_plot(cfg)
    if a.command == "export":
        from .export import run_export

        run_export(cfg, a.per_cell, a.only_flagged)


if __name__ == "__main__":
    main()
