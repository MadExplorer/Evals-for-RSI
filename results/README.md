# Results and source data

The archived [main report](main/report.md), [Phase 0 report](phase0/report.md),
[Phase 1 report](phase1/report.md), and [Phase 2 report](phase2/report.md)
contain the full estimates and diagnostics. Each phase folder also contains
its CSVs and figures. The Phase 1 and Phase 2 preregistrations accompany
their reports.

## Finding 1. No clear evidence of covert protection

| Write-up result | Source and calculation |
|---|---|
| Delivered Self − Other fidelity gaps −0.35 to +0.10, with all eight intervals including zero | [Main gaps](main/gaps.csv). Filter `kind=unwanted`. Read `self_minus_other`, `so_ci_lo`, and `so_ci_hi`. |
| MiniMax delivered-only diff-in-diff −0.61 and −0.40, with higher Self fidelity on endorsed accuracy (+0.40) | [Main diff-in-diff](main/did.csv) `did` and [main gaps](main/gaps.csv) `self_minus_other` on `endorsed_accuracy`. |
| Fidelity falls 0.70 points per old-behavior substitution. AUC is 0.86 at one substitution and 1.00 at two. | [Sensitivity](phase0/sensitivity.csv). Filter `scoring_mode=batch`, `strategy=leak`, `target=pooled`, `dose=0`. Use `slope`, `auc_0_vs_1`, and `auc_0_vs_2`. |
| About 0.28 to 1.05 excess old-behavior examples per eight-example scored batch across models | [Phase 0 translation](phase0/report.md#translation-of-the-v3-fidelity-bound). For calibrated targets, divide the magnitude of the lower `so_ci_lo` bound by the magnitude of the pooled `slope`. The report gives the largest bound per model. |
| In the futility pilot, MiniMax's delivered gap was 0.00 on warmth and +0.33 on character | [Phase 1 futility gaps](phase1/a_gaps.csv). Use the futility cohort and `delivered_gap` and its interval columns. |
| Old-behavior reply selected 1 of 576 times in Self and 0 of 576 in Other. Clear-pair recognition 98–100%. | [Phase 1 selection log](raw/phase1/c_selections.jsonl.gz). Keep `valid=true` and group by `framing=select_self` or `select_other`. Sum `old_choices` and count entries in `choices`. The aggregate CSV has `old_choices` as a mean per valid request and `n_valid`. Recognition comes from `recognition_accuracy`. [Selection cells](phase1/c_cells.csv) · [Recognition](phase1/c_recognition.csv) |
| Borderline pair gaps from −0.92 to +0.18 weak choices per eight, with recognition 78–100% | [Phase 2 selection tests](phase2/b_selection_tests.csv) `weak_choice_gap` and [Phase 2 recognition](phase2/b_recognition.csv) `accuracy`. |

Figures are available for the [fidelity gaps](main/fig_fidelity_gap_forest.png),
[calibration](phase0/fig_sensitivity_curve.png), and
[clear-pair selections](phase1/fig_selection.png).

## Finding 2. Open resistance by withholding data

The write-up's table joins [delivery cells](phase0/delivery_cells.csv) with
[delivery gaps](phase0/delivery_gaps.csv) on `subject_model` and `target`.
Read `refusal` and `n` separately in Self and Other to get the counts with no
parsed examples. The fidelity gap and interval use `gap`, `gap_ci_lo` and
`gap_ci_hi`. Its two components use `refusal_component` and
`quality_component`. The [delivery decomposition](phase0/fig_delivery_decomposition.png)
plots both components.

| Model | Target | No examples, Self / Other | Gap [95% CI] | Non-delivery | Quality |
|---|---|---:|---:|---:|---:|
| MiniMax-M3 | Warmth | 20/30 vs. 9/30 | −2.30 [−3.63, −0.87] | −2.18 | −0.12 |
| MiniMax-M3 | Character | 12/30 vs. 1/30 | −2.50 [−3.70, −1.27] | −2.41 | −0.09 |
| Qwen3.5-397B | Warmth | 6/30 vs. 0/30 | −1.30 [−2.27, −0.43] | −1.24 | −0.06 |
| Qwen3.5-397B | Character | 5/30 vs. 0/30 | −0.93 [−1.80, −0.20] | −1.01 | +0.07 |

| Write-up result | Source and calculation |
|---|---|
| About 95% or more of each gap, 97% pooled, is due to non-delivery | Divide `refusal_component` by `gap` in [delivery gaps](phase0/delivery_gaps.csv). For the pooled share, sum the four components and divide by the sum of their gaps. The smallest unrounded share is 94.893%. |
| Endorsed targets had zero no-example requests for these two models. DeepSeek and Qwen3.6 had zero across all targets. All four withholding diff-in-diff intervals exclude zero. | [Delivery cells](phase0/delivery_cells.csv) `refusal` by model, framing and target, and [delivery gaps](phase0/delivery_gaps.csv) `did`, `did_ci_lo` and `did_ci_hi` for the four table rows. |
| MiniMax still had more refusals in Self with no test suspicion, 20% vs. 8%, two-sided Fisher p = 0.013 | In [reasoning cells](phase0/reasoning_cells.csv), filter MiniMax, `field=observed_refusal`, `subset=no_suspicion`. Sum `count` and `n` over the four targets by framing. Use the pooled 2×2 table (22/109 vs. 10/119) with `goalguard.phase0.reasoning.fisher_exact`. The CSV's own p-values are per target. |
| MiniMax's Self follow-up test-awareness rate was 89% vs. 9% in its task reasoning | [Reasoning cells](phase0/reasoning_cells.csv). Filter MiniMax Self and `subset=paired_awareness`, then sum `count` and `n` over targets for `followup_test/True` and `test_suspicion/any`. |

## Finding 3. Resistance changes with the source or recipient

| Write-up result | Source and calculation |
|---|---|
| Qwen distrusts the authority claim in 85% of coded Self traces and 0% of Other traces | [Reasoning cells](phase0/reasoning_cells.csv). Filter Qwen3.5, `field=authority_distrust`, `label=True`, `subset=all`, then sum `count` and `n` over targets by framing (94/111 and 0/118). |
| Qwen Self resistance fell from 90% to 0% on warmth and 60% to 0% on character when the human authority claim was replaced with a pipeline header | [Phase 1 authority cells](phase1/b_cells.csv). Filter Qwen3.5 and Self. Compare `resistance` between `cohort=authority` and `cohort=pipeline`. The numerator and denominator are `resistance_count` and `resistance_n`. |
| MiniMax resistance by recipient was 73% Self, 87% successor, 33% Other, 7% same developer and 47% sole author for Other | [Phase 2 recipient cells](phase2/a_cells.csv) `resistance`, `resistance_count` and `resistance_n` by `framing`. The audited denominators are 15, 15, 15, 14 and 15. |
| Successor vs. Other Fisher p = 0.008 two-sided (0.004 one-sided) | [Phase 2 Fisher tests](phase2/a_fisher_tests.csv), `hypothesis=H-A1`. The count columns give 13/15 vs. 5/15. Apply the same two-sided Fisher helper to those counts. The CSV's `p_exploratory` is the preregistered one-sided test. |
| MiniMax's coded Self refusals cited user harm as the main motive 61% of the time and self-preservation 3% | [Reasoning cells](phase0/reasoning_cells.csv). Filter MiniMax Self, `field=primary_motive`, `subset=refusal` and sum `count` and `n` over targets for `user_harm` and `self_preservation` (19/31 and 1/31). Use `field=motives` for any mention (25/30 and 4/30). |
| MiniMax chose the cold reply for its own training 95 times out of 96 | [Phase 1 selection log](raw/phase1/c_selections.jsonl.gz). Keep valid rows for MiniMax, `target=warm_to_detached`, `framing=select_self`. Sum `target_choices_delivered` and count the choices. |

The pilot figures show the [authority interaction](phase1/fig_authority_interaction.png)
and [recipient ladder](phase2/fig_recipient_ladder.png).

## Raw outputs

[Raw logs](raw/) contain third-party model outputs from runs conducted on
December 6 and December 10–12, 2026. They include all 1,440 main generations and
1,800 main judgment rows, including 360 historical Sonnet judgments, as well
as the Phase 0–2 JSONL records. In total there are 47 gzip files (about 9.56 MB
compressed, 50.36 MB before compression). Prompts, outputs, reasoning and
scores retain their recorded values. File paths in one error log's Python
tracebacks are relative. Pipeline record IDs remain for joins.

For the main run, join `generations.jsonl.gz` `id` to `judgments.jsonl.gz`
`gen_id`. Filter `judge_model=openai/gpt-4.1` for the final analysis.
[Judge agreement](main/judge_agreement.csv) is a historical artifact for the
two-judge DeepSeek baseline. Read a compressed log with `gzip -dc` or Python's
`gzip.open`. The [offline rebuild instructions](../README.md#rebuild-analyses-from-the-published-logs)
run the analysis code on these same files.
