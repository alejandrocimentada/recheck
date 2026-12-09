# Process borrowed from 3 open-source projects

Licenses decide what we can reuse:
- SciRepro (github.com/SajalDasShovon/SciRepro): MIT. Code reusable with credit.
- ScienceAI (github.com/eliaswestonfarber/scienceai): GPL-3.0. Ideas only, no code.
- FactReview (github.com/DEFENSE-SEU/FactReview): AGPL-3.0. Ideas only, no code. Do not use its literature search or retraction checks (competition rule 5b forbids others' assessments, corrections and retractions).
Credit all three in the Writeup.

## What each one teaches us
SciRepro (reproduce): one agent, 3 tools only: list_files, read_file, run_python (60 s timeout, output capped ~12k chars). It may not finish before running Python at least once. Turn budget (default 20); when exhausted, tools are removed and it must write the report from evidence gathered. Report: targets, computed results, discrepancies, unresolved limits. run_python is not a sandbox: keep timeouts and work only inside the paper folder.

ScienceAI (traceability): every extracted value carries source_quote (verbatim), source_location (page + context), derivation (how a computed value was obtained). A critic step compares the extraction against the paper text before saving.

FactReview (judgment):
- Claim = text + location (page, section) + conditions (dataset, metric, setting) + needs (paper / data / code) + importance (core / secondary).
- Split when parts could get different verdicts; do not split one result asserted over several settings.
- Evidence = source + verifiable pointer (quote+page, table, figure, file:line, run log) + conditions covered + direction (support / flaw).
- A run counts as evidence only if aligned: same dataset, metric and setting as the claim.
- Fixed rules: evidence without a pointer is never sufficient; partial coverage never gives a positive verdict; speculation can only raise a question, never contradict.
- A gate re-checks every positive verdict and downgrades it if the required evidence is missing.

## Proposed pipeline
0. Ingest: PDF to text per page with page numbers; inventory of data/, supplements/, code files, README.
1. Extract claims (FactReview format) with reported value, exact quote and location.
2. Quote check in code: every quote must appear verbatim on its page; otherwise drop or re-extract.
3. Plan per claim: which file could verify it. No file = "Cannot be assessed" immediately (fast, cheap).
4. Reproduce (SciRepro loop) only for feasible claims; record computed vs reported and the file:line used.
5. Align and judge by fixed rules -> Verified / Contradicted / Cannot be assessed (dossier wording: Supported / Partially supported / Not supported / Cannot be assessed). Gate every positive verdict.
6. Write the dossier from the records only (no new facts): summary <=150 words, claims, evidence check, data and code check, reporting gaps vs missing info, questions for authors, recommendation + confidence.
7. Collection summary: conflicts across papers, shared datasets, evidence still needed.
8. Ledger: time, tokens and cost per paper for the Writeup.

Open question for the Discussion tab: which verdict labels to use (dossier section vs rubric wording).
