# 04 - What to build (rev. 2, approved 7 Dec 2026)

## Product
A command-line **reproducibility auditor**. Point it at any paper folder (or a folder of folders). For each paper it writes `dossier.md` + `dossier.json`, then one `collection_summary.md/.json` and a `ledger.json` (time, calls, tokens, cost).

```
python -m auditor run <papers_dir_or_one_paper> --out outputs/
```
Env vars: `ANTHROPIC_API_KEY` (required for the default provider), `AUDITOR_CLAUDE_MODEL` (default `claude-sonnet-5-5`, set in one config file); Gemini alternative: `AUDITOR_PROVIDER=gemini` + `GEMINI_API_KEY`.

## Core features (3), each mapped to the rubric and to the user's pain
| # | Feature | What it does | Rubric | Laura's pain (03-user) |
|---|---|---|---|---|
| 1 | **Recompute** (numeric layer) | Field-agnostic forensic checks on the paper's own numbers (p from statistic + df, CI vs estimate incl. log scale, % vs counts, table totals, N consistency, GRIM), plus re-analysis of the folder's data/code by a sandboxed Python agent. Rounding-aware tolerance, strict Contradicted rule. | Review quality 30 | "Do the headline numbers come out of these tables? Do the p-values match?" |
| 2 | **Judge** (inference layer + verdict) | Fixed checklist per main claim (population/design, multiple comparisons, independent validation, confounding, effect size vs significance, sample independence, overreach), each point with a verbatim quote. Decision table, then verdict in both label sets + evidence tier + confidence. Figure-only is capped at Partially. | Review quality 30, Judgment 10 | "Was 'detects cancer' tested on the right population?" and "don't accuse over rounding" |
| 3 | **Trace** (verified pointers + dossier) | Every finding carries a pointer that **code verifies** before it's written: quote appears verbatim on the cited page, the table/sheet/cell or file:line exists, the run log exists. Anything unverified is dropped or downgraded. Dossier in the 7 required sections, built from records only. | Traceability 25 (tie-breaker) | "Verify any point in 30 seconds and paste it into my report" |

Cross-cutting (not features, but required): single command (Reproducibility 10), budget + ledger (Speed 10, Cost 10), README + one documented failure (Writeup 5).

## Final pipeline (per paper)
Code steps are free and deterministic. LLM steps use `claude-sonnet-5-5` (default; Gemini Flash as alternative) with JSON-schema output, capped concurrency, and 429 backoff.

| Step | Who | What | Output |
|---|---|---|---|
| 0. Ingest | code (+ vision fallback) | PDF -> text **per page** (PyMuPDF); pages with no text layer (scanned) -> page image to Gemini vision for transcription, marked as OCR'd with section headings, tables (`find_tables`), figure captions. Inventory every file: data (csv/tsv/xlsx/xls/json/rda/rds/parquet...), code (.py/.R/.ipynb...), supplement PDFs. Profile each data file (sheets, header row, columns, n rows, sample values). **Exclude** correction/erratum/retraction/comment documents (filename + first-page text), logged. README read for file descriptions only; links in it are never followed (Decision 2). | `paper.json`, `inventory.json` |
| 1. Claims | LLM x1 | From abstract + conclusions: up to 8 findings (core before secondary) plus up to 2 application claims (separate cap; an application claim never displaces a finding), in FactReview form (text, quote, page, section, conditions, needs: paper/data/code, importance). | `claims.json` |
| 2. Quote gate | code | Each quote must match its page verbatim (whitespace/hyphenation/Unicode-normalised). On failure: one re-ask, then drop. | verified claims |
| 3. Number extraction | code + LLM fallback | Regex for standard stat formats; the model extracts what regex misses (non-standard formats, tables). **Quote gate applies to both.** Items: test statistics with df and p, estimates with CI, k/n (x%), mean ± SD with n, totals, Ns, each with page + quote. | `numbers.json` |
| 4. Forensic checks | code | Feature 1 checks on all extracted numbers, trying every reasonable reading. Result: pass / **inconsistent** (strict rule) / ambiguous -> reporting gap. | `checks.json` |
| 5. Map | LLM x1 | Link claims to their evidence: which numbers/checks, which tables/figures, which data files could test each claim. No feasible file -> "Cannot be assessed" path immediately. | `plan.json` |
| 6. Reproduce (data **and code**) | LLM agent, only if data/code exist | Everything runs on a **temp copy of the folder; inputs are never modified** (checked by hash before/after). Data: SciRepro-style loop, one session per paper: `list_files`, `read_file`/`profile`, `run_python` (60 s timeout, output capped). Turn budget ~8. Code: read it, find the entry points, run them in a subprocess with a timeout (Python; R only if Rscript exists, else "could not run"), capture outputs, and compare them with the paper's reported values. Also review the code for problems (hardcoded results, data leakage, train/test overlap, seeds) with a file:line pointer. Records reported vs computed with file:sheet:row/col or file:line and the code used. | `runs.json` + logs |
| 7. Inference check | LLM x1 (batched over claims) | Feature 2 checklist; every point has a verbatim quote, gated by code as in step 2. | `inference.json` |
| 8. Figures | LLM vision, conditional | Only for claims whose evidence is figure-only: render that page and read it. Capped at Partially. | appended to evidence |
| 9. Verdict | code | Decision table (01-validate), both label sets, evidence tier, confidence; positive verdicts re-gated. | `verdicts.json` |
| 10. Dossier | LLM x1 + code | **Exactly the 7 sections from the brief:** Summary (<=150 words), Main claims, Evidence check, Data and code check (verified / failed / could not run, **including pipeline step failures**), Reporting gaps (**documented problems**) separate from **Missing information**, Questions for the authors, Recommendation + confidence. The LLM writes only the summary and the questions, from the records. **The recommendation and confidence come from fixed rules (below).** Code fills everything else and re-verifies every pointer. | `dossier.md/.json` |
| Collection | code + LLM x1 | **Shared data detected in code:** accession IDs (GEO/SRA/dbGaP/Synapse/ArrayExpress/DOIs of datasets...), cohort/dataset names, identical files (SHA-256). LLM: conflicting findings across papers (each side quoted + gated), evidence still needed. | `collection_summary.*` |
| Ledger | code | Wall time, calls, tokens, estimated cost per paper. | `ledger.json` |

### Recommendation and confidence: fixed rules (code, not the model)
Over the **core** claims (importance = core):
- **Reject:** at least half of core claims Contradicted.
- **Major revision:** any core claim Contradicted, OR any serious design flaw on a core claim, OR more than half of core claims "Cannot be assessed" **and** a documented problem exists.
- **Minor revision:** no core claim Contradicted; documented problems are reporting gaps only, or some claims only Partially supported.
- **Accept:** all core claims Supported, no documented problems.
- **Confidence** comes from the evidence tiers: **High** if most core verdicts are tier 1-2 (recomputed from data/tables), **Medium** if mostly tier 3 (internal consistency), **Low** if mostly tier 4 / Cannot be assessed. A pipeline step failure lowers confidence one level.

### Never fail a paper
- Every step is wrapped: an exception or timeout is recorded (step, error, what was skipped) in "Data and code check", and the run continues with what exists. Each paper runs isolated, so one paper's failure never stops the collection.
- A minimal dossier is **always** written (all 7 sections; failed parts say so and claims fall back to "Cannot be assessed").
- Scanned PDFs: vision fallback per page (step 0). Huge files: size limits, then profile + row sampling, logged as "sampled". Unknown formats: inventoried as "unreadable format", noted as missing information.
- Global timeouts per step and per paper. LLM JSON is validated against schemas, with one repair retry, then the fallback.

**Budget:** ~4-5 LLM calls for a paper without data, ~10-13 with data (agent turns). Target: under 3 min and under $0.05 per paper (estimate until measured).

## Stack (all free)
Python 3.11+ · `google-genai` (Gemini, free tier) · PyMuPDF · pandas, openpyxl, xlrd, pyreadr · scipy (statistics) · pydantic (schemas) · asyncio + semaphore, backoff retry · pytest. No database, no web UI.

## Built for any paper (Decision 5)
No file names, columns or topics from the starter papers in code or prompts. File types are detected by extension and content, and tables are profiled generically. Tests on the starter papers live in `tests/` and are never imported by the pipeline.

## Later (not in the demo)
Download public datasets the paper cites (rule 5a) · OCR for scanned PDFs · R execution in a container · hybrid retrieval (BM25 + embeddings) for long papers · flash-lite for cheap steps (test Tue) · HTML dossier viewer · confidence calibration on more papers.

## Schedule (our deadline: **Wed 9 Dec 18:00** UTC-4; official 23:59)
| When | Goal |
|---|---|
| **Mon 7, now-15:00** | Steps 5-6 (short). Public GitHub repo, skeleton, config, ledger, step wrapper. |
| **Mon 7, 15:00-24:00** | **Walking skeleton:** all steps 0-10 + collection in a simple version, so every starter paper gets a valid 7-section dossier. **Before the first full run:** write `tests/expected.json` from the PDFs. Then run all 5. Commit each working step. |
| **Tue 8, morning** | Deepen step 3-4 (forensic checks, rounding, strict rule) with unit tests: synthetic numbers + planted errors. |
| **Tue 8, afternoon** | Deepen step 6 (data agent + code execution). Eval script (agreement, false accusations, planted errors, correction errors, ledger). Alejandro reviews a sample. flash-lite test. |
| **Tue 8, evening** | Fix top failures, robustness tests (scanned PDF, huge file, unknown format, code folder), figures (vision). Pitch doc updated. |
| **Wed 9, until 14:00** | **Feature freeze 14:00.** README as landing page, documented failure, run details, credits. |
| **Wed 9, 14:00-18:00** | Buffer: video, Writeup, final clean-clone run. **Submit by 18:00.** |
