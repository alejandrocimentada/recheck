# 05 - Differentiate

## The insight the others miss
**Checking a paper isn't an opinion problem but a reconciliation problem.** Reported values are the forecast, recomputed values are the actual, and the job is to reconcile the two with a tolerance band. The same holds for claims: what the paper concludes vs what the evidence licenses. Reconciliation is done by code and rules, with an audit trail. The language model only reads, maps and explains. It never decides on its own, and it never gets the last word on a citation.

## Why the alternatives fall short (from 02-problem)
| Alternative | What it gets wrong | What we do instead |
|---|---|---|
| Human review | Judges claims without re-running anything, and rarely points to evidence | Recompute every number we can, and point to page/table/file:line |
| statcheck, GRIM | Correct but narrow: one check type, one reporting style, no verdict on the claim | The same methods (credited) plus CIs, percentages, totals, Ns and data re-analysis, rolled up into a verdict per claim |
| Generic LLM reviewers | Generic, weak on soundness, can invent evidence | The LLM never gets the last word: verdicts come from a decision table, and every quote is checked in code |
| LLM error-finders (Black Spatula, YesNoError) | Flag possible errors and rely on humans to sort real from false | Strict Contradicted rule (all readings must fail) + rounding-aware tolerance; ambiguous items become questions, not accusations |

## Three things only we combine
1. **Works with or without data:** forensic checks give every paper real checks. When data or code exist, it re-runs them.
2. **Evidence tier on every verdict:** the reader sees *how* a verdict was reached (raw data > tables > internal consistency > text only), not just the verdict.
3. **No unverified pointer reaches the dossier:** quotes, cells, lines and run logs are all re-verified in code. That's the rubric's zero-score risk, removed by construction.

## Why it matters to the user (03-user)
- Laura can trust a flag because she can open its pointer in 30 seconds, and she won't be the one who accuses authors over rounding.
- A research platform can filter findings by verdict and tier in JSON before building hypotheses on them.
