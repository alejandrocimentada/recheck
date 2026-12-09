# Documented failure: a false accusation on Parsons 2008 (IDH1)

Recheck once told a paper it was wrong when it was not. This is the worst error a reviewing tool can make, so we
record what happened, why, how we caught it, and what we changed. Every number below comes from the run records.

## What happened

On 7 December 2026, a development run on all five starter papers (Claude via `claude -p`) labelled this claim
**Contradicted**, tier 1:

> C1: "Recurrent mutations in the active site of IDH1 were found in 12% of GBM patients." (Parsons et al. 2008)

The stated reason was "reported numbers do not hold: T1: computed 3.80952 vs reported 12%; G1: computed 2.68456 vs
reported 12%". The paper was right. The folder's summary table (`data/table_2_frequently_altered_genes.csv`) gives
IDH1 point mutations in 12 of 105 tumors, and another target of the same claim had already reproduced 12/105
exactly.

## Why it happened

Two safeguards failed at the same time.

1. **A denominator copied from the paper.** The recompute script read `data/ParsonsGBM08.rda`, table `GeneAlterGBM`.
   That table has 875 rows but only **23 distinct samples**, a subset of the study's tumors, and IDH1 mutations
   in 4 of them. The script divided those 4 samples by **105**, a number it took from the paper rather than from
   the data. It then reported `n_used = 105`. Our denominator check compared that self-reported `n_used` with the
   denominator the paper states (105). The two matched, so the check passed. It never looked at how many units the
   file actually holds.
2. **A confirmation that was not independent.** A mismatch counts only if a second, independently written script
   confirms it. The second script read the same `.rda` table, counted the same 4 samples, and got the same 3.8%.
   Two scripts agreeing on the same partial file is one measurement made twice, not a confirmation. Its own note
   even printed the summary-table row (`IDH1 12/105`), which should have counted against the accusation.

## How we found it

The evaluator (`tests/eval.py`) lists every Contradicted verdict for hand review, because false accusations are the
error we care about most. The reference set (`tests/expected.json`, written before any run) accepts "verified" or
"cannot be assessed" for this claim, so the evaluator also flagged it as a disagreement. Reading the run's
`records.json` (targets, script outputs, confirmation note) showed the copied denominator and the repeated file.

## A fix we rejected

Our first fix said a mismatch does not count when another target of the same claim reproduces a k/n within one
percentage point of the disputed percentage. It made this case pass, but it was tuned to this single case and could
hide real errors in other papers. We removed it (commit `47055c8`) and fixed the causes instead.

## The fixes (commits `47055c8`, `6d04e45`, `e840de7`)

1. **The population is counted by code, not reported by the script.** For the table a script used, code counts the
   distinct units actually present: distinct values in a column that identifies units (named like `Sample`,
   `Patient_ID`, `SubjectID`, `cell_barcode`, `USUBJID`). A result is **never comparable** if the file holds fewer
   units than the script's n, or fewer than the paper's stated n. If no identifier column exists, code counts
   distinct rows and says the check was approximate. Summary tables (one row per group, with count or percentage
   columns) are exempt, because their rows are not units.
2. **Confirmation must be independent.** The second script must name the file, table and columns its value comes
   from. It counts only if it passes the same population check, and only if it uses a different file, table or set
   of columns than the first script. Otherwise the mismatch stays unconfirmed and cannot become Contradicted.
3. **Two files that disagree are a finding, not an accusation.** If an independent second script on a different
   file gets a different value, the dossier reports "data files inconsistent: X gives a, Y gives b" under Reporting
   gaps, and the claim is **Cannot be assessed**.

The first version of fix 1 caused a regression. It treated `Tumor type`, a column with 9 categories, as the sample
count, and three correct Verified verdicts on another paper dropped to Cannot be assessed. The cache rebuild showed
it immediately. Identifier columns are now judged strictly by name: one unit word plus identifier words only. A bare
unit word must be singular and have more than 10 distinct values.

## Tests

In `tests/test_alignment.py` (synthetic data only, no starter-paper content):

| Test | What it proves |
|---|---|
| `test_denominator_copied_from_paper_onto_partial_file_is_not_comparable` | A partial file (23 units) with n = 105 is refused |
| `test_units_counted_by_code_and_count_columns_ignored` | Units come from an identifier column; count columns are not units |
| `test_confirmation_on_same_partial_file_is_not_independent` | Same file and method, or a partial population, does not confirm |
| `test_same_file_confirmation_does_not_confirm_a_mismatch` | End to end: the mismatch stays unconfirmed |
| `test_two_files_disagree_is_a_finding_and_cannot` | Disagreeing files produce the Reporting-gaps entry and Cannot be assessed |
| `test_unit_id_columns_from_other_fields`, `test_unit_id_columns_by_name` | Identifier names from clinical, omics, single-cell, survey and ecology data; categories rejected |
| `test_no_unit_column_falls_back_to_rows_marked_approximate` | Row-count fallback, marked approximate |
| `test_summary_table_check_not_applied`, `test_aggregated_tables_without_count_words_are_summaries` | Per-group tables are not treated as populations |
| `test_bare_unit_column_with_few_values_is_a_group` | `Case` with yes/no values is a group, not 2 units |

And in `tests/test_verdict.py`, `test_near_ratio_in_another_target_does_not_excuse_a_mismatch` checks that the
rejected rule stays removed.

## Result

The same run was rebuilt from cached model answers (no new calls). C1 is now **Cannot be assessed**, with the
reason "the file holds only 23 distinct 'Sample' values but the script used n = 105: the denominator was not
counted from the data". Across the five papers, agreement is 15 of 20 expected claims (all 15 that were extracted)
and there are no Contradicted verdicts.

## What remains open

- Identifier columns are recognised by name. A dataset with unusual names falls back to the approximate row
  count, and a summary table is exempt, so a copied denominator on a summary table is not caught by this check. It
  is still subject to the other guards (stated denominator, the script's own flags, degenerate results) and to
  independent confirmation.
- The confirmation script is still written by a model. Independence is enforced on what it reads (file, table,
  columns), not on its reasoning.

---

# Second documented failure: an adjusted value compared with a crude one (Meigs 2008, C8)

## What happened

On 8 December 2026, the final development run before the code freeze (Claude via `claude -p`, commit `521b971`)
labelled this claim **Contradicted**, tier 2:

> C8 (paraphrased; Meigs et al. 2008, p. 10): whatever the clinical variables, people in the highest genotype-score
> group had 2.6 times the risk of those in the lowest.

The stated reason was "reported numbers or stated order do not hold: T7: computed 2.48698 vs reported 2.6". The
paper was not shown to be wrong. The recompute script divided the cumulative incidence in the highest score group
by that in the lowest, using the Figure 1B counts in the folder (`data/figure_1b_diabetes_incidence_counts.csv`).
That is a **crude** risk ratio. The paper's 2.6 is an **adjusted** estimate. The sentence itself says "irrespective
of clinical variables", and the one before it says that adjusting for family history and common risk factors did not
weaken the association. These are two different metrics, so 2.49 and 2.6 cannot
contradict each other. The script even said so in its own note: "Unadjusted risk ratio of cumulative incidence;
paper's 2.6 is sex-adjusted OR". It still reported the run as aligned.

## Why it happened

1. **No guard compared how the two values were defined.** The guards checked the population (units counted by
   code, stated denominators) and the script's hedging words ("assumed", "proxy", "differs"). A note that names a
   different metric without one of those words passed. Nothing read the paper's text to see whether its value was
   adjusted or came from a model.
2. **The independent confirmation could not help.** The second script tried eight crude risk and odds ratios on
   the same counts. None gave 2.6, so it confirmed the mismatch. Independence was enforced on what the second script
   read, but the comparison was wrong for both scripts in the same way: no crude ratio from these counts is the
   paper's adjusted estimate.

## How we found it

The evaluator lists every Contradicted verdict for hand review. This claim is outside the reference set, so the
evaluator could not score it and flagged it as "to hand-review". Reading the run's `records.json` (target, script
note, confirmation output) showed the crude-versus-adjusted comparison. Comparing adjusted with crude estimates is
common in medical papers, and also appears in economics (regressions with controls) and ecology (mixed models), so
we fixed it as a rule, not for this paper.

## The fix

**Adjusted versus crude is never comparable.** A recomputed value is not comparable when both of these hold:
- **The paper's value is adjusted or model-based.** The rule reads the paper's own text: the quote, the text around
  it on the same page (±400 characters, with line-end hyphenation such as "Adjust- ment" rejoined), and the
  target's description. It looks for words like adjusted, controlling for, multivariable, regression, Cox, logistic
  or mixed model, covariates, accounting for, or "irrespective of / independent of" followed by variables, factors,
  age or sex. It applies only to effect measures (ratios, risks, odds, hazards, "factor of", fold, coefficients,
  differences, gaps), never to a count or a proportion.
- **The script computed a crude value.** Either it says crude or unadjusted, or it does not say that it fitted the
  model. A value the script read directly from a table in the folder is exempt, because that table already holds the
  paper's own figure.

A first version also caught three P values that the script had read directly from Meigs's Table 3 (the paper's
own adjusted values). The cache replay showed this at once, and the "read from a table" exemption was added.

## Tests

In `tests/test_robustness.py` (synthetic text from several fields):

| Test | What it proves |
|---|---|
| `test_adjusted_paper_value_vs_crude_script_is_not_comparable` | Medicine (adjusted OR vs crude RR), economics (wage gap from a regression with controls), ecology (mixed-model effect vs crude ratio), epidemiology (multivariable Cox HR vs events per person-years) |
| `test_adjusted_rule_does_not_fire_when_metrics_agree_or_value_is_a_count` | A crude value in the paper, a script that fitted the adjusted model, and a count near the word "adjusted" are all left alone |
| `test_adjusted_rule_does_not_fire_for_a_value_read_from_the_papers_own_table` | A value read from the folder's table is not called crude |
| `test_text_around_finds_the_paper_text_near_a_quote`, `test_text_around_handles_words_hyphenated_at_line_ends` | The paper's surrounding text is found even when the PDF splits words across lines |

## Result

The same run was rebuilt from cached model answers (no new calls). C8 is now **Cannot be assessed**, with the reason
"the paper's value is adjusted or model-based ('Adjustment' in the paper's text) but the script computed a crude
value: different metrics". Across the five starter papers there are no Contradicted verdicts. One other value is
affected by the rule: in a generality paper (Gorman 2014), a raw mean difference that happened to match a
model-weighted estimate (−0.11) is now not comparable, which is the honest reading.

## What remains open

- Whether a value is adjusted is recognised from words in the paper. A paper that reports an adjusted estimate
  without any of these words nearby (for example only in a table footnote on another page) is not caught by this
  rule. Independent confirmation and the other guards still apply.
