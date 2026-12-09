# 01 - Validate the idea (rev. 3, approved 7 Dec 2026)

## Fit with Alejandro's strengths (score: 8 / 10)
| Challenge need | Proof point | Fit |
|---|---|---|
| LLM pipeline with structured JSON, retrieval, grounded answers | Cami: file indexing, SQLite FTS5, answers grounded in local files | Strong |
| Vision on images (figure-only claims) | Tcg.rd: AI card recognition from photos | Strong |
| Comparing reported vs recomputed numbers, judging when a gap is real | **Demand planner: forecast vs actual, variance analysis, tolerance bands** | Strong |
| Re-running statistics on tables (counts, rates, tests, CIs) | ML study (LSTM forecasting), pandas | Medium |
| Clear dossier writing, honest uncertainty, pitch | Product sense and writing | Strong |
| Judging biomedical methods (genetics, single-cell, survival) | none | **Gap** |

The core loop of this product is a demand planner's job: **reported value = forecast, recomputed value = actual, discrepancy = variance**, with a tolerance band that decides whether the variance matters.

## Riskiest gaps
1. **Domain judgment:** judges compare against expert reviews of papers from any field. A generic LLM critique is vague or invented, which hurts Review quality (30) and risks a fabricated citation (scores zero for that claim).
2. **Too many "Cannot be assessed":** most judging papers will ship little or no raw data. If only raw-data reproduction counts, most claims end up unassessed and Review quality drops even though our honesty is right.

## How to cover them (carried into the design)

### 1. Focus on main claims
Extract only the paper's **main claims from the abstract and conclusions (cap ~5-8 per paper)**. Numbers anywhere in the paper are evidence for those claims, not claims of their own. This keeps the dossier readable, speeds the run and makes it cheaper.

### 2. Two layers per main claim
| Layer | Question | Who decides | Output |
|---|---|---|---|
| (a) Numeric reproducibility | Do the numbers behind the claim hold up? | **Code** (deterministic checks; the LLM only maps numbers to checks) | Verified / Contradicted / Cannot be assessed per number |
| (b) Inferential support | Does the evidence justify the conclusion as worded? | **LLM with a fixed checklist**; every point backed by a verbatim quote checked in code | Supported / Partially / Not supported, plus questions for the authors |

Layer (b) checklist, field-agnostic:
- Study design and population match the claim (e.g. diagnosed cases vs a screening population; case-control vs cohort)
- Multiple comparisons: how many tests, is there a correction?
- Independent validation: held-out or external cohort vs same-data evaluation
- Confounding and adjustment
- Effect size vs significance (a significant effect can still be small)
- Sample independence (e.g. relatives counted as separate cases)
- Overreach: is the claim's wording stronger than the evidence?

Final verdict: explicit decision table (rev. 3, replaces "weaker of the two"):
| Numbers (a) | Inference (b) | Verdict | Tier shown |
|---|---|---|---|
| Contradicted (strict rule, see section 3) | any | **Contradicted / Not supported** | the tier of the failing check |
| Reproduced from data/tables | justified | **Verified / Supported** | raw or summary tables |
| Reproduced from data/tables | overreach (claim stronger than evidence) | **Partially supported** | raw or summary tables |
| No data, but internal checks pass | justified | **Partially supported** | internal consistency only |
| Nothing checkable (no numbers, no data) | any | **Cannot be assessed** | text only |
| any of the above | serious design flaw (with verbatim quote) | lowered one level | unchanged |

Hard limits: (b) alone can never give Supported. Figure-only evidence is capped at Partially supported. Each verdict shows both label sets (Decision 3 in 00-brief).

### 3. Forensic checks that need no raw data (code, field-agnostic)
These run on numbers extracted from the PDF text and tables with their location, so every paper gets real checks:
- **P-value from test statistic + df** (t, F, chi², z, r) vs reported P (respecting "<" and the reported precision)
- **CI vs estimate:** the estimate lies inside its CI. Symmetric on the linear scale for means and differences, **on the log scale for OR/HR/RR**. The CI implies a P that matches the reported P.
- **Percentages vs counts** (k/n = reported %)
- **Table totals:** rows and columns sum to the stated totals and Ns
- **Sample-size consistency** across abstract, text, tables and figure captions
- **GRIM test:** a mean of integer data is possible given n and the reported decimals
- (when data exists) recompute the same quantity from the data/supplement files

**No false accusations (strict Contradicted rule):** a forensic check may say Contradicted only when every input is reported and the test is unambiguous. Before flagging, try every reasonable reading: one- or two-sided, the usual test variants (e.g. chi² with/without continuity correction, Fisher), rounding. Contradicted only if none of them match. Otherwise the finding goes to **Reporting gaps** or **Questions for the authors**, never to the verdict. GRIM runs only when the data are clearly integers and n is known.

**Rounding-aware tolerance:** a reported value matches when the recomputed value rounds to it at the paper's own precision (e.g. "35%" matches 34.5-35.49%, "P = 0.01" matches 0.005-0.0149, "P < 0.01" means below 0.01). A difference beyond rounding means Contradicted. Inputs that are themselves rounded widen the band (interval arithmetic), so rounding is never flagged as an error.

### 3b. Speed and cost budget (20 pts)
- **~10 model calls per paper:** 1 claim extraction, 1 number-to-check mapping, about 1 per claim for layer (b), 1 dossier. Code checks cost nothing.
- Flash by default. A stronger model only for layer (b) and only if the free-tier key can call it (checked in AI Studio/API); otherwise Flash everywhere. Everything we submit is tested on that key.
- Parallel per claim, with **capped concurrency** and **wait-and-retry with backoff on 429** rate-limit errors.
- Figures go to vision only when a main claim depends on a figure.
- **Ledger** per paper: wall time, calls, input/output tokens, estimated cost. It goes into the Writeup.
- Target (estimate until measured): under 3 min and under $0.05 per paper.

### 4. Evidence tier on every verdict
Each verdict states the strongest evidence behind it:
1. **Recomputed from raw/participant-level data** (folder data or public data the paper cites)
2. **Recomputed from summary/supplementary tables**
3. **Internal consistency only** (forensic checks on the paper's own numbers)
4. **Text only** (the paper asserts it; nothing to recompute)

Higher tiers allow higher confidence, and the dossier's recommendation confidence follows the tiers.

### 5. Figures
**Evidence from figures only can never give more than "Partially supported".** Values read from images (vision) are approximate, so they're never used to say Verified or Contradicted.

### 6. Fixed honesty rules (from FactReview)
No pointer means no verdict. Partial coverage is never positive. Speculation can only become a question. Every quote must appear verbatim in the source, otherwise it is dropped. Default to "Cannot be assessed".

### 7. Measure it (tests/expected.json)
- Before the first full run, write the **expected verdict for each main claim** of the 5 starter papers in `tests/expected.json`. Each has its source (verbatim quote + page from the PDF). The pipeline never reads this file; only the eval script does. Alejandro reviews a sample on Tuesday.
- Nothing known about these papers from memory or outside sources ever goes into prompts or code (rule 5b, Decision 5). The expected file is built only from the PDFs and folder files.
- Tests: (1) verdict agreement with expected.json; (2) **false-accusation test:** every Contradicted is hand-reviewed, target 0 false; (3) **planted errors:** alter 3 numbers in a temp copy and confirm they are caught; (4) the 2 correction errors as a hidden test; (5) the ledger on all 5 papers.
- The accuracy table becomes a pitch slide.

## Other risks
- Time (72 h, solo): one paper end to end by Tue morning, then scale.
- Cost: Gemini Flash for extraction and mapping; a stronger model only for layer (b). Log time and cost per paper.
- Code in unseen folders: run it in a subprocess with a timeout, inside a temp copy of the folder.
- Number extraction from PDFs (tables, Unicode minus signs, "×10⁻⁵"): normalise in code and keep page + quote for each number.

## Verdict: GO, with this angle
**An AI reproducibility auditor.** For each main claim it checks two things: do the numbers hold up (recomputed in code, at the paper's own rounding), and does the evidence justify the conclusion (fixed checklist, quoted). Every verdict carries its evidence tier and an exact location. It recomputes what it can and plainly says what it can't.
