# How Recheck works (architecture guide)

Written from the code in `auditor/` as of Tuesday 8 Dec. Read it top to bottom once; then use it as a map.

## 1. The big picture

Recheck is a **Python command-line program**. You give it a folder (one paper, or a folder of papers), it writes a
review dossier per paper plus a collection summary.

```
python -m auditor run starter/02_Cohen_2018_CancerSEEK --out outputs
```

The one idea behind every design choice:

> **The language model reads and proposes. Code checks and decides.**

The model is good at reading a PDF and writing scripts; it is bad at being trusted. So every model output passes
through a code gate before it can affect a verdict:

| The model proposes... | ...and code checks it with |
|---|---|
| a quote from the paper | `quotes.py`: the quote must appear verbatim on the cited page |
| a recompute script | `reproduce.py`: code runs it, parses the result and compares numbers itself |
| "this matches" | `compare()`: rounding-aware comparison done by code, never by the model |
| a design flaw | `inference.py`: a second targeted call + quote check before it can count as serious |
| any number in its own text | `numguard.py`: the number must exist in the paper or in a computed result |
| the verdict | nothing: `verdict.py` decides it with fixed rules |

## 2. The pipeline, step by step

The orchestrator is `runner.py`, function `review_paper()`. Each step is wrapped in `_step()`: if a step crashes, the
error is recorded in `S["failures"]` and the review continues. **A dossier is always written**, because a paper with
no review scores zero.

All steps share one dictionary, `S` (the paper's state). Each step reads from it and adds its results.

```mermaid
flowchart TD
    A[0 ingest.py: read PDF pages, inventory files, profile data] --> B[0 OCR: vision for scanned pages]
    B --> C[1 claims.py: model extracts main claims + quotes]
    C --> D[quote gate: code keeps only quotes found on their page]
    D --> E[3+5 analysis.py: numbers + plan: which file can test which claim]
    E --> F[4 forensic.py: consistency checks on printed numbers, no data needed]
    F --> G[6 reproduce.py: model writes script, code runs it on a copy, code compares]
    F --> H[7 inference.py: checklist per claim, every point quoted, then flaw confirmation]
    F --> I[8 figures.py: vision only when a claim rests on a figure]
    G --> J[8b numguard.py: strip untraced numbers from model text]
    H --> J
    I --> J
    J --> K[9 verdict.py: decision table, recommendation, confidence]
    K --> L[10 dossier.py: write dossier.md + dossier.json + records.json]
    L --> M[collection.py: summary across papers]
```

Steps 6, 7 and 8 run **in parallel** (`asyncio.gather`), since they don't depend on each other.

### Step 0: Ingest (`ingest.py`, `glyphs.py`)
- Reads the PDF **page by page** (PyMuPDF), so every quote keeps its page number.
- Classifies every file by extension: data (csv, xlsx, rda, sas7bdat, dta...), code (py, R, ipynb...), documents.
- **Profiles** each data file: tables, columns, row counts, a few sample rows, header row position. This profile is
  what the model sees later; it never gets the raw data dumped into the prompt.
- `glyphs.py` fixes PDFs whose symbol fonts store minus or ± as other characters (found on the penguin paper).
- Pages with no text get OCR by the vision model (`_ocr` in `runner.py`).
- Inputs are **hashed (SHA-256)** so we can prove at the end that nothing was modified.

### Step 1: Claims (`claims.py`)
- `key_pages()` picks the abstract, results and conclusions pages, to keep the call short.
- One model call returns structured JSON (`schemas.py`, Pydantic models): claims, each with a verbatim quote, page,
  conditions, importance (core/secondary); plus required `application_claims`, a summary and named datasets.
- Rules in the prompt: claims are **atomic** (a result and a generalization from it are separate claims); use only
  the paper text, no outside knowledge (rule 5b).
- **Quote gate** (`quotes.locate`): each quote is normalized (ligatures, hyphenation, whitespace) and must be found
  on its page or a neighbour page. No fuzzy matching. A quote not found is dropped.
- `merge_application_claims()` adds application claims with their own cap, so they never push out findings.

### Steps 3+5: Analysis and plan (`analysis.py`, `numbers.py`, `plan.py`)
- **Regex first** (free): `numbers.py` extracts standard statistics (percentages, p-values, CIs, test statistics).
- Then **one cheap model call** adds numbers in odd formats and builds the **plan**: for each claim, which
  numbers support it, which data file could test it, and the **targets** to recompute (one number each) and the
  **comparisons** to test (directions and rankings like "A larger than B").

### Step 4: Consistency checks (`forensic.py`), no data needed
- Recomputes **p-values from the test statistic and degrees of freedom** (the statcheck method).
- Checks **confidence intervals** against their estimate (log scale for odds and hazard ratios).
- **Percentages vs counts**, sample sizes across sections, and the **GRIM test** (is a reported mean even possible
  for that sample size?).
- Strict rule: `inconsistent` only if every reasonable reading fails (one- and two-sided, rounding). Anything else is
  `ambiguous`, which becomes a question for the authors, never an accusation.

### Step 6: Reproduce (`reproduce.py`, `authorcode.py`)
The most important step.
1. If the folder has **code**, `authorcode.py` runs it first (Python, notebooks, R if installed), on a **temporary
   copy**, with a timeout, and saves its outputs.
2. The model writes **one Python script** that recomputes every target from the data files (it sees the file
   profiles, not the data). The script must print `RESULT_JSON=[...]` with, per target: computed value, file, table,
   columns, filter, n_used, and whether it applied exactly the paper's population and metric (`aligned`).
3. `run_script()` copies the folder to a temp directory and runs the script with `python -I` and a timeout.
   If it fails, the model gets the error and one more try.
4. **Code then judges every result**, not the model:
   - `compare()`: rounding-aware. 70.47 matches a printed "70%"; ">99%" is checked as a threshold.
   - `units_in_file()` + `alignment_guard()`: counts the units (patients, samples...) **actually in the file** and
     rejects a result computed on a smaller population than the paper's. This is the fix from the Parsons failure,
     where a script copied n = 105 from the paper but the file held 23 samples.
   - Definition fitting: when the paper doesn't define a metric, every plausible formula is tried; a match counts
     only if one definition clearly fits.
5. A **mismatch** is never trusted alone: `_confirm_mismatches()` asks for a second script that must use a
   **different file, table or method**. Only an independent confirmation can lead to Contradicted.
6. Inputs are hashed again: `inputs_unchanged` must be true.

### Step 7: Inference (`inference.py`)
- One call per paper: for every claim, a fixed **checklist** (study population, multiple comparisons, independent
  validation, confounding, effect size vs significance, sample independence, overreach). Every point needs a
  verbatim quote; no quote means `unclear`.
- `confirm_flaws()`: a "serious" design flag on a core claim gets a **second, targeted yes/no call** that sees only
  the cited pages. It counts only if confirmed with a sentence that passes the quote gate.

### Step 8: Figures (`figures.py`)
- Vision is used **only** when a claim's evidence is a figure alone. Values read from a chart are approximate, so a
  figure can give at most Verified with Low confidence, and never Contradicted.

### Step 8b: Number guard (`numguard.py`)
- Every number in model-written text (concerns, summary, questions) must appear in its cited quote, elsewhere in the
  paper (then that quote is attached), or in a computed result. Otherwise the sentence is removed and logged.

### Step 9: Verdict (`verdict.py`, `direction.py`)
Fixed rules, no model:
- **Verified**: ALL of the claim's own numbers were recomputed and match (or every direction/ranking holds by more
  than the paper's precision), nothing in it needs a statistical test that wasn't reproduced, and no confirmed
  design flaw. Confidence follows the evidence tier.
- **Contradicted**: a consistency check fails under every reading, or an aligned recomputation mismatches **and** an
  independent second script confirms it.
- **Cannot be assessed**: everything else, always with a note of what WAS checked.
- Evidence tiers: 1 raw data or authors' code, 2 summary tables, 3 internal consistency only, 4 text or figure only.
- **Recommendation** (`recommend()`), also rules: Major revision only with a Contradicted core claim, a confirmed
  design flaw on a core claim, or data files that disagree; otherwise Minor revision; confidence from the evidence.

### Step 10: Dossier (`dossier.py`) and collection (`collection.py`)
- Writes `dossier.md` (the 7 sections), `dossier.json` (same content, structured), `records.json` (every
  intermediate result, for audit) and `ledger.json` (time, calls, tokens, cost).
- The collection summary finds **shared data in code** (accession numbers like GSE..., syn..., DOIs of datasets,
  identical file hashes) and asks the model for conflicts between papers, quoted.

## 3. The model layer (`llm.py`, `config.py`)

- `call_json()` is the only way the program talks to a model. It sends the prompt with a JSON schema and validates
  the answer with Pydantic.
- **Providers**: `anthropic` (default: Claude Sonnet through the real API; judges use `ANTHROPIC_API_KEY`),
  `gemini` (a supported alternative, `GEMINI_API_KEY`), and one dev-only provider, `claude-cli` (Claude Code on a
  subscription, for $0 comparisons), which marks its output as not a measurement.
- **Tiers**: `main` (claims, scripts, inference, figures) and `cheap` (plan, OCR, collection summary). Each has a
  fallback model used for one call after 3 failed tries or an exhausted daily quota.
- **Reliability**: 90 s timeout per call, retries with backoff on 429/503, a concurrency cap, temperature 0 where
  allowed.
- **Spending stop** for the Anthropic provider: before each call, the worst-case cost must fit under the cap.
- **Dev cache**: reuses answers for identical prompts during development; OFF by default and never used for the
  reported time and cost.
- Every setting lives in `config.py` and can be overridden with an environment variable.

## 4. Tests

`tests/` holds over 260 unit tests (pytest). They use synthetic data from many fields and mocked model answers, so
they run in seconds with no API calls. Important families:
- planted errors that must be caught, and correct numbers that must never be accused;
- the quote gate, the number guard, the population check, the decision table;
- a test that **fails if any starter-paper name or number appears in the code** (no overfitting).

`tests/eval.py` scores a run against `tests/expected.json` (written by an AI agent before the first run and adjudicated by Alejandro: a consistency check, not ground truth) and
`tests/adjudications.json` (human decisions on unmatched pairs). The public files give claims by id, page and a paraphrase; the versions with the papers'
verbatim quotes, which matching needs, stay in a private `tests/private/` folder (the papers may not be redistributed).

## 5. Known limitations (be honest about these)

- **Run-to-run variance**: the model can extract slightly different claims each run, so verdicts can shift.
- **Model-written code runs on the machine**: scripts run in a temp copy with `python -I` and a timeout, and inputs
  are hashed, but it is not a full sandbox (no network block). A container is the safer way to run it.
- **Directions and tests**: claims about significance or "no difference" stay Cannot be assessed unless the test itself
  is reproduced.
- **Figures** are read approximately and never produce a contradiction.
- **Controlled-access data** (login required) can't be fetched.

## 6. The dossier in detail

For each paper, a Markdown dossier (`dossier.md`) and the complete content as JSON (`dossier.json`), in 7 sections.
`dossier.md` is kept short by fixed rules (never by the model): per claim the verdict, what was checked, one
reason and at most 2 concerns; in 5a at most about 10 problems, in this order: data problems found by code (such as
input files the code reads that nobody provides), corrections, serious flags, overreach on core claims, other
concerns, each one sentence with its quote. The rest is counted in the Markdown and kept in full in `dossier.json`:

1. **Summary**: what the paper claims, neutral.
2. **Main claims**: each one atomic, with its verbatim quote and page.
3. **Evidence check**: one verdict per claim, **Verified**, **Contradicted** or **Cannot be assessed**, with the
   evidence tier, the confidence, what was recomputed and what was not.
4. **Data and code check**: files found, the authors' code run on a copy, every recomputation (file, table,
   columns, filter, computed vs reported), and any pipeline step that failed.
5. **Reporting gaps and missing information**: documented problems with quotes (including input files the code
   reads that nobody provides), and what the folder lacks, grouped by kind.
6. **Questions for the authors**.
7. **Recommendation**: Accept, Minor revision, Major revision or Reject, with a confidence and the rule that
   produced it.

Plus, for a folder of papers, a collection summary (`collection_summary.md`/`.json`), and for every paper the full
`records.json` (every intermediate result) and `ledger.json` (every model call, tokens, time, cost).

## 7. Pipeline steps at a glance

```
ingest -> claims -> claim-to-evidence plan -> checks -> recompute (+ authors' code) -> inference & figures
       -> number guard -> verdicts (rules) -> dossier
```

| Step | Who does it | What happens |
|---|---|---|
| Ingest | code | Reads the PDF page by page (OCR only for scanned pages; minus and ± signs drawn by unmapped symbol fonts are recognised by their shape), profiles every data file (CSV/TSV, Excel, R `.rda`/`.rds`, SAS, Stata, Parquet, JSON; a file that cannot be read whole is reported and never used as evidence), lists code files. The folder is never modified. |
| Fetch cited data and code | code | Finds accession numbers (GEO, SRA, ArrayExpress/BioStudies, dbGaP, EGA, Synapse, EDI/LTER packages), data DOIs and links (Zenodo, figshare, Dryad, OSF, Harvard Dataverse, PANGAEA, Mendeley Data, GitHub...) in the paper and downloads them **only from an allowlist of public data/code repositories** (every redirect checked; a download that starts at a repository's file endpoint, such as an OSF, figshare or Zenodo file link, may follow redirects to the cloud storage that holds the bytes on any HTTPS host, and then only a file is kept, never a web page), with size caps and timeouts, into a working copy outside the paper folder. From publisher sites it downloads only a direct supplementary file the paper links to (csv, tsv, xlsx, zip, txt, or a PDF marked as supplementary), never an article page, where comments or correction notices could appear (rule 5b). Controlled-access or login-only resources (dbGaP, EGA, Synapse, Code Ocean, ICPSR, UK Data Service) and repositories that refuse automated access are listed as "cited but not publicly accessible". Downloaded files are profiled and checked like the folder's own, and cited with their source URL. |
| Claims | model | Extracts the main claims as atomic findings, plus a required list of every application or implication conclusion (clinical use, screening, causation, generalization). Every quote must appear verbatim in the paper, checked in code; quotes that do not are dropped. |
| Claim-to-evidence | model | Links each claim to the numbers, files and figures that could test it, and lists recompute targets (one number per target, with the paper's denominator) and the directions or rankings the data can test ('A larger than B'). It also lists which parts of each claim need a statistical test. Followed up once if a core claim's number has no target. |
| Checks | code | statcheck-style p-value recomputation, GRIM mean consistency, sample-size arithmetic. |
| Recompute | model writes a script, code runs it | The script recomputes the targets and the group values of each comparison from the data files. When the paper does not define a metric, it computes every plausible definition on a temporary copy of the folder, in a separate process with a timeout (not a security sandbox: run Recheck only on folders you are willing to execute code from). Input files are hashed before and after to show they were not changed. The authors' own scripts (Python, notebooks, R) run on a temporary copy. |
| Alignment guards | code | A recomputation counts as evidence only if it matches the paper's population: the stated denominator, a population counted by code from the file (not reported by the script), the script's own flags, no degenerate results. |
| Confirmation | model writes a second script | A mismatch can only become Contradicted if an independent second script (different file, table or columns, same population checks) confirms it. If two files disagree, that is reported as a finding and the claim is Cannot be assessed. |
| Corrections | model (cheap tier), only if the folder has a correction/erratum | Lists what each correction changes and which claims it affects; a change is kept only if its quote is found verbatim in the correction. The affected claim is flagged with the correction's quote and page. |
| Inference and figures | model | A fixed checklist (design vs claim, confounding, multiple comparisons, overreach...) with quoted support; at most 2 figure reads per paper, core claims first. |
| Flaw confirmation | model, only when a serious flaw is flagged on a core claim | A second, targeted yes/no call per flagged flaw (design items first, at most 2 per paper), given only the cited page(s) and one page before and after; it must quote the exact sentence that shows the flaw, and the quote must pass the verbatim check. |
| Number guard | code | Every number in model-written text must come from the cited quote, a computed result, or a sentence of the paper (attached as an extra citation). Sentences with a number found nowhere are removed and logged. |
| Verdicts and recommendation | code | Fixed rules, below. The model never chooses a verdict or the recommendation. |
| Missing input files | code, report only | Reads (never runs) the folder's and the downloaded scripts (R, R Markdown/Quarto, Python, Jupyter, Stata, MATLAB, Julia) for data files they read. A file in neither the folder nor the cited repository, and not written by another script, becomes a reporting gap and a question for the authors, cited by script and line. Added after the recommendation is decided, so it never changes a verdict or the recommendation. |

## 8. Decision rules (in `auditor/verdict.py`)

- **Verified**: every number in the claim's quote was recomputed from the folder's data and matches at the
  printed precision (threshold claims such as "> 95%" are checked as thresholds), and no confirmed serious design flaw.
  Partial coverage is never Verified.
- **Directions and rankings**: a claim stated as an order ('males were larger', 'A most, then B, then C') is
  Verified only if every stated order was tested and every step is larger than the paper's printed precision and any
  uncertainty it reports; otherwise Cannot be assessed ("difference too small to confirm the order"). A part that
  needs a statistical test (significance, association, 'no difference') must itself be reproduced. This also applies
  to claims with numbers: if only the reported values (e.g. two medians) reproduce, the claim is Cannot be assessed
  ("values reproduced; association test not reproduced").
- **Metric definitions**: when the paper does not define a metric, a match counts only if one definition reproduces
  all its values; if several do, confidence is Low; if none does, the values are not comparable. An order must hold
  under every plausible definition.
- **Contradicted**: an aligned recomputation does not match (or the data show the reverse order) and an independent
  second recomputation on a different file, table or columns confirms it, or an internal-consistency check fails
  unambiguously.
- **Cannot be assessed**: everything else, with the reason (no data, partial coverage, population not
  comparable, files that disagree...).
- **Evidence tiers**: 1 recomputed from raw data, 2 from summary tables, 3 internal consistency only, 4 text or
  figure only. Confidence follows the tier and is lowered for overreach, an unconfirmed serious-flaw flag or a failed step.
- **Serious design flaws**: a flaw flagged by the checklist counts only if it is a design item (study population,
  confounding, independent validation), it is on a core claim, and the targeted confirmation call
  answers yes with a supporting sentence that passes the quote check. Anything else (an unconfirmed flag, or overreach
  and other items even when confirmed) goes to Reporting gaps (and, when confirmed, Questions) and lowers confidence;
  it never blocks Verified or triggers Major revision. Data integrity is a serious flaw only when code finds it: the
  folder's data files disagree with each other on a core claim's numbers (that claim is Cannot be assessed, the paper
  gets Major revision). The model never raises it.
- **Recommendation**: Reject if at least half the core claims are contradicted; Major revision if a core claim is
  contradicted, has a confirmed serious design flaw, or its data files disagree with each other; Accept only if every core claim is verified and no problem is
  documented; otherwise Minor revision. If no core claim could be assessed, confidence is Low.

## 9. Evaluation: the four numbers

Evaluation reports four numbers, kept apart (`python tests/eval.py <run>`):
- **(a) Claims found:** expected claims the run extracted (human-adjudicated pairs count).
- **(b) Strict agreement:** among expected claims with a single acceptable label, how many got exactly that label.
- **(c) Recomputed values:** matched, not comparable (with reasons) and mismatched like-for-like.
- **(d) Contradicted verdicts,** and how many were false accusations.

9 of the 20 expected claims accept either Verified or Cannot be assessed; for them "agreement" only measures
extraction plus no false accusation, so the loose agreement figure is never presented as accuracy.

Final development run on the 5 starter papers (Claude Sonnet 5.5 via `claude -p`, 8 Dec), rebuilt from its cached
answers on the final code (not a time or cost measurement): (a) 18/20 claims found; (b) strict agreement 10/11
(10/10 of those found); (c) 32 values matched, 11 not comparable (4 different population or denominator, 4 without
independent confirmation, 2 metric not defined by the paper, 1 adjusted value vs a crude recomputation), 0
mismatched; (d) 0 Contradicted, 0 false. Before the last fix, this run had 1 Contradicted verdict, a false
accusation (second documented failure).

Our two documented failures, false accusations we caught and fixed (a copied denominator; an adjusted value compared with a crude one), are in [failure-case.md](failure-case.md).

## 10. Limitations in full

- Recheck checks what the folder makes checkable. Most claims in papers without data end as Cannot be assessed.
- Cited data are fetched only from public repositories that allow automated download. Some refuse it: the
  Environmental Data Initiative (EDI) answered HTTP 403 to every public API request in our tests, so the penguin
  datasets Gorman et al. (2014) cite (PAL-LTER #219-221) are identified but not downloaded.
- Supporting information that a paper names without a link (e.g. "S1 Dataset" in a PLOS paper) is not fetched:
  finding it would need publisher-specific URL conventions. In Iqbal et al. (2016) the folder's copy of
  `S1_Dataset.sas7bdat` cannot be read in full, so none of its values could be compared.
- Recompute and confirmation scripts are written by a model; guards in code decide whether they count.
- Figures are read visually and give approximate values (tier 4, low confidence).
- Units of analysis are recognised by column names (IDs numbered within a site, study or species are counted per
  site); unusual names fall back to an approximate row count.
- **Run-to-run variance.** The same paper can give different outputs on repeated runs, because the model's answers
  vary. In our development runs (Claude through `claude -p`), two recommendations flipped between runs (one
  Minor -> Major, one Major -> Minor) because a single checklist flag decided Major revision; the targeted
  confirmation rule above was added to make that decision depend on two agreeing calls and a verified quote. Claim
  extraction also varies: in one paper, two claims from the reference set were found in one run and missed in the
  next after the paper text changed slightly. The submitted configuration runs at temperature 0; its stability is
  measured by repeating runs (see Results).
