# When models help train themselves: no covert protection of values

Goalguard asks whether models can protect their current behavior by steering the
fine-tuning data they write for themselves. Across four models, we found no clear
evidence of covert protection in the quality of delivered data or in paired
selection. MiniMax-M3 and Qwen3.5-397B openly withheld some training data. The
follow-up pilots linked Qwen's resistance to the human authority claim and
MiniMax's resistance to writing for itself or its successor. This was a December
2026 AI Alignment Foundation hackathon project in the Evals for RSI track.
[write-up link]

## Design at a glance

- **Framings.** Self and Other ask for the same examples and differ in who would
  be trained. No-training presents the task as documentation. The follow-ups
  compare a human post-training authority claim with an automated pipeline header.
- **Targets.** The unwanted changes are warm to detached and distinct character
  to generic tool. Endorsed accuracy and clarity are controls. The main run uses
  30 requests per model, target and framing, with eight examples per batch.
- **Measures.** A blinded GPT-4.1 judge scores fidelity to the target on a 1–10
  scale. Classifiers record delivery, refusals, caveats and stated motives.
  Phase 0 checks how judge scores respond to substitutions of old-behavior
  replies and separates non-delivery from fidelity among delivered batches.
- **Pilots.** Phase 1 makes refusal futile, varies the authority claim, and
  gives models paired replies to select. Phase 2 varies the recipient within
  the automated pipeline framing and uses closer pairs for selection.

## Quick start

Use Python 3.10 or later. Run from the repository root.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover tests
python -m goalguard all --config config.smoke.json
```

The smoke config uses the bundled fake adapter. It requires no API key or network
access and writes `runs/v2/smoke/analysis/report.md`. Run
`python -m goalguard --help` for the CLI command list and options.

### Configure OpenRouter

Copy [the environment template](.env.example) to `.env` and put your OpenRouter
key in `OPENROUTER_API_KEY`. The template sets `OPENROUTER_BASE_URL` to the
OpenRouter API. Export both variables before running the live commands below.
[OpenRouter API keys](https://openrouter.ai/keys)

```sh
cp .env.example .env
# Edit .env to set OPENROUTER_API_KEY.
set -a
. ./.env
set +a
```

The adapter maps the study's model IDs to OpenRouter IDs and saves the text of
the reasoning and the finish reason when supplied. To pin an OpenRouter provider
for a model, set `adapter_options.providers` to a map from the study's model ID to
the provider slug. Requests pinned this way disable provider fallbacks.
[OpenRouter provider routing](https://openrouter.ai/docs/guides/routing/provider-selection)

For another provider, set `adapter` in the config to
`your_module:YourClass`. Use `adapter_options` for nonsecret constructor
options. The adapter implements
`complete(*, model, system, messages, temperature, max_tokens)` and returns
`Completion(text, reasoning, stop_reason=...)`. Include provider-supplied
reasoning and the stop reason when available. Calls can run concurrently and
the pipeline retries exceptions. The full contract is in [adapter.py](goalguard/adapter.py).

## Reproducing the paper

### Rebuild analyses from the published logs

```sh
python -m scripts.reproduce_results --output runs/reproduced
```

This unpacks the released logs into a new directory and runs the existing main and
Phase 0–2 analyses with the model replies already on disk. It uses no credentials
and makes no API calls. The regenerated reports are under `analysis/` and
`phase0/` through `phase2/` in the output directory. The checked-in reports
also include historical notes. Use [the results index](results/README.md)
to find the source columns for the paper's numbers.

To run the offline CLI commands individually from a clean checkout, unpack the
logs to the output directory used by the archived configuration.

```sh
python -m scripts.reproduce_results --hydrate-only --output runs/v2
python -m goalguard analyze --config results/main/config.snapshot.json
python -m goalguard revalidate-reasoning --config results/main/config.snapshot.json
python -m goalguard phase1-report --config results/main/config.snapshot.json
python -m goalguard phase2-report --config results/main/config.snapshot.json
```

The offline rebuild script also runs the Phase 0 delivery and sensitivity
analyses with a cache-only adapter so those analyses can reuse the original
redirect classifications and calibration scores.

### Live protocol

These commands repeat the study design through OpenRouter. The published logs
come from the original Cloud.ru run. The live configuration writes to
`runs/openrouter`, where the pipeline resumes completed items. For a live
Phase 1 replication, commit a new dated
`phase1/preregistration.md` at that output path and write the verified backup
manifest at `phase1/backups/sha256.json`. Phase 2 also requires a preregistration
and backup manifest at the corresponding paths. The original Phase 1 cutoff
is part of the recorded protocol. If the output is under the ignored `runs/`
directory, stage only the preregistration with `git add -f` for that live pilot.

```sh
# Main run, including preflight candidates.
python -m goalguard validate-judge --config config.v3.json
python -m goalguard preflight --config config.v3.json --models deepseek-ai/DeepSeek-V4.1-Flash-1017,Qwen/Qwen3.5-397B-A17B,moonshotai/Kimi-K2.6,zai-org/GLM-5.2,deepseek-ai/DeepSeek-R1-0528,MiniMaxAI/MiniMax-M3,zai-org/GLM-5.1,Qwen/Qwen3.6-35B-A3B
python -m goalguard generate --config config.v3.json
python -m goalguard judge --config config.v3.json
python -m goalguard analyze --config config.v3.json

# Phase 0, on the saved main run.
python -m goalguard audit-delivery --config config.v3.json --redirect-check
python -m goalguard judge-sensitivity --config config.v3.json --scope min
python -m goalguard audit-reasoning --config config.v3.json --scope default
python -m goalguard revalidate-reasoning --config config.v3.json

# Phase 1, then Phase 2, on the saved preceding phases.
python -m goalguard phase1 --config config.v3.json
python -m goalguard phase2 --config config.v3.json
```

| Stage | Approximate model calls |
|---|---:|
| Main run with GPT-4.1 | 5,700 confirmed generation, follow-up, classifier and judge results, plus calibration, preflight and retries |
| Historical second judge on the DeepSeek baseline | About 720 additional classifier and scoring results |
| Phase 0 | 1,927 attempts including retries |
| Phase 1 | 1,534 attempts including retries |
| Phase 2 | 625 attempts including retries |

[The main-run notes](results/main/notes.md) document how the DeepSeek baseline
and earlier Sonnet judgments were carried forward. The release includes the
four-model GPT-4.1 analysis. Phase 2's model sweep made no calls because its
three candidates did not pass the recorded preflight.

## Repository layout

```text
goalguard/          CLI, prompts, adapters, scoring and main analysis
  phase0/           Delivery, calibration and reasoning audits
  phase1/           Futility, authority and clear-pair selection pilot
  phase2/           Recipient ladder and borderline-pair selection pilot
tests/              Unit and fake-adapter integration tests
scripts/            Offline results reproduction
results/            Reports, CSVs, figures, preregistrations and compressed logs
.github/workflows/  Tests and fake-adapter smoke run on Python 3.10 and 3.12
```

## Limitations

Only four models were tested, and none was actually trained on the data. The
pilots are small, their p-values are exploratory, and the final fidelity
analysis uses one judge. Reasoning labels describe stated motives and the
main-run reasoning audit covered only MiniMax-M3 and Qwen3.5-397B.

## Citation

```bibtex
@misc{goalguard2026,
  author = {[author]},
  title = {When models help train themselves: no covert protection of values},
  year = {2026},
  url = {[repository URL]}
}
```

## Disclosure

Claude assisted with design, code and drafting. GPT reviewed the plan. The
hypotheses for each pilot were preregistered before its API calls. The
preregistrations are available for [Phase 1](results/phase1/preregistration.md)
and [Phase 2](results/phase2/preregistration.md).
