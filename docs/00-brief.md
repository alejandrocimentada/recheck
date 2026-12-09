# 00 - Brief: AI Robotix Hackathon (Kaggle)

## Task in one sentence
Build a system that takes any paper folder (paper.pdf, README, data/, supplements/), redoes the analysis where the data allows, labels each main claim Verified / Contradicted / Cannot be assessed with an exact source pointer, and writes one review dossier per paper plus a collection summary.

## Deadline and time box
- Opens Mon 7 Dec 2026 00:00, closes **Wed 9 Dec 2026 23:59, Dominican Republic time (UTC-4)**. ~72 h total.
- Judges use the Writeup + the linked repo as they are at the deadline. One submission only.
- Steps 1-6 (thinking) must end by ~Mon 7 Dec 22:00 (20%). Target submit: Wed 9 Dec by 18:00 (buffer).

## Input / output
- Input: one folder per paper, same format as the starter set. Judging papers are **unseen, any field**, data varies (may have code, may have nothing).
- Output per paper: Markdown dossier + JSON. Dossier sections (fixed by the brief):
  1. Summary (<=150 words) 2. Main claims, numbered 3. Evidence check: verdict per claim + citations
  4. Data and code check: verified / failed / could not run 5. Reporting gaps (problems) kept separate from missing information
  6. Questions for the authors 7. Recommendation (Accept / Minor / Major / Reject) + confidence
- Output per collection: conflicting findings, studies sharing data, further evidence needed.

## Deliverables (all in one Kaggle Writeup)
- Public GitHub repo: code, setup instructions, single command or notebook on any paper folder.
- Project doc (README): how it reads papers, checks claims vs data/figures/code, writes dossiers.
- **One documented failure** and why it happened.
- Run details: every model + version + API provider, estimated time and cost per paper / per collection.
- Video (YouTube/Drive link or Media gallery). English or Spanish.
- Credit all reused code/models/data (SciRepro MIT; ScienceAI + FactReview ideas only).

## Judging (100 pts)
| Criterion | Pts | What wins it |
|---|---|---|
| Review quality | 30 | Re-runs analysis where possible, catches real problems, right labels |
| Traceability | 25 | Exact, correct location for every finding (page/section/figure/table/file:line) |
| Judgment under uncertainty | 10 | Says "Cannot be assessed" instead of guessing |
| Speed | 10 | Run time per paper |
| Cost | 10 | API cost per paper |
| Reproducibility | 10 | One command, valid output on any folder |
| Writeup clarity | 5 | Clear design + one failure |
- **A fabricated citation scores zero for that claim. No review for a paper = zero for that paper.**
- Tie-breakers: Traceability, then Review quality. -> Verbatim-quote check in code is the #1 safety feature.

## Rules that shape the design
- AI-assisted coding: not restricted. Any model/API allowed, must be disclosed. Keys only from env vars; judges use their own keys (so: Gemini, one env var `GEMINI_API_KEY`, state it in README).
- Allowed evidence: files in the paper folder, **including corrections/errata in the folder** (rule 5a; organizers' answer, 8 Dec), + public datasets/code **the paper itself cites**, which the system finds and downloads itself (rule 5(a)(ii); judging papers may come without their data). Forbidden (5b): searching outside for peer reviews, replications, commentaries, corrections, retractions, re-analyses.
- No hand-editing of outputs. Competition data must not be redistributed (starter/ stays git-ignored).
- Individual; participant must be based in DR and registered under the same name on Kaggle.
- No max time/cost, but cheaper/faster wins points -> cheap model for bulk work, strong model only where it matters; skip reproduction when no file can test a claim.

## Inventory: what each starter paper actually provides
No folder ships **code**. Data falls into 3 kinds: (A) raw/processed study data that allows real re-analysis, (B) numbers transcribed from the paper itself (only internal-consistency checks), (C) nothing usable.

| # | Paper | PDF | Data / supplements in folder | Kind | What can really be checked |
|---|---|---|---|---|---|
| 01 | Meigs 2008, T2D genotype score (NEJM) | 12 p, text only (no images) | `table_3_model_discrimination.csv` (C stats + CIs), `figure_1b_diabetes_incidence_counts.csv` (3 score bins: at risk / cases), `supplements/correction.pdf` (fixes Table 2 P value for rs864745 and Fig 1A y axis) | B | Incidence by score bin (41/605, 169/1562, 45/267) and trend; C-statistic deltas vs claims (0.900 -> 0.901, P=0.49). Participant data is dbGaP controlled -> core model claims "Cannot be assessed" from raw data. Appendix not downloadable. |
| 02 | Cohen 2018, CancerSEEK (Science) | 7 p, 17 images | One workbook, 11 sheets: S1 primers, S2 tumor mutations (1,029 rows), S3 proteins, **S4 per-patient clinical + CancerSEEK score/result (1,817 rows)**, **S5 plasma mutations**, **S6 protein concentrations (45 cols)**, S7 concordance, **S8 localization of 626 positives**, S9 model coefficients, S10 confusion matrix, S11 counts by type/stage | A | Real re-analysis: sensitivity by cancer type/stage, specificity, localization accuracy, S10 vs S8 consistency. **Already checked: S4 gives 7/812 normals positive (>99% specificity) and 626/1,005 cancers positive.** Authors' R code is on GitHub but linked only from the README, not cited in the paper -> not used (Decision 2). Supplementary methods PDF not in folder. |
| 03 | Strittmatter 1993, APOE e4 (PNAS) | 5 p, 8 images (scanned figures: binding assays) | `table_1_allele_frequencies.csv` (E2/E3/E4 freq, chromosome denominators for 83 FAD patients, 91 controls, 1,000-person reference), `reported_e4_frequency_one_patient_per_family.csv` (0.50 +/- 0.06 vs 0.16 +/- 0.03) | B | Allele counts from freq x chromosomes, chi-square / Fisher test of E4 enrichment, check that +/- values match SE formula. Note Table 1 counts relatives (non-independent) -> methods concern. Binding-avidity claims: figures only -> image read or "Cannot be assessed". |
| 04 | Parsons 2008, GBM genomics (Science Express) | 13 p, 17 images | `table_2_frequently_altered_genes.csv` (10 genes, counts + %), `figure_2_idh1_survival_summary.csv` (n 11 vs 79, median OS 3.8 vs 1.1 y), **`ParsonsGBM08.rda`** (Bioconductor: GeneAlterGBM 875 alterations x sample, GeneCovGBM 372k coverage rows, GeneSampGBM 41k, BackRatesGBM) + .Rd docs | A (partly) | Recompute per-gene mutation counts/% for TP53, PTEN, IDH1 etc. from GeneAlterGBM vs Table 2; check % arithmetic. Readable in Python via `pyreadr` (no R installed). Survival claim: only medians, no event times -> log-rank not reproducible. Supplement not in folder. |
| 05 | Mathys 2019, AD single-cell (Nature) | 24 p, 128 images; + supplementary_information (5 p), reporting_summary (4 p), author_correction (1 p) | 8 supplementary tables: S1 48 subjects' metadata, **S2 DEGs per cell type (Ex/In/Ast/Oli/Opc/Mic, 10-17k genes each) + model comparisons + bulk comparison**, S3 pathology + nuclei QC, S4 gene modules + GO, S5 trait associations, S6 subpopulation markers (9,366), S7 Mic1 vs DAM overlaps, S8 sex-difference stats (.xls) | A (summary level) | Recount DEGs per cell type at stated thresholds, up/down split, sex split, cohort size/sex balance from S1, overlap sizes in S7. Raw snRNA-seq on Synapse (controlled) -> clustering claims "Cannot be assessed". The correction (evidence at runtime since 8 Dec; excluded with `AUDITOR_USE_CORRECTIONS=0` to test whether the system notices by itself) says S2 columns Y/Z labels were swapped. Code availability cites a public GitHub tool. |

Key takeaways for the build:
1. Kind A papers (02, 04, 05) are where "redo the analysis" earns Review-quality points; Kind B (01, 03) gets arithmetic/statistics consistency checks; everything else must honestly be "Cannot be assessed".
2. Need: xlsx/xls/csv/rda readers, PDF text with page numbers, and image reading (Gemini vision) for figure-only claims.
3. Correction PDFs in the folder are evidence (see Decision 1); with the setting off they remain our test of whether the system catches those errors by itself.
4. Unseen papers may include code folders: plan a sandboxed run step even though no starter paper has code.

## Decisions (approved 7 Dec 2026)
1. **Correction PDFs (changed 8 Dec after the organizers' answer):** corrections/errata inside the paper folder ARE evidence (rule 5a); 5b only forbids searching outside for others' assessments. They are read apart from the paper's text; when a correction changes a value, the affected claim is flagged with the correction's exact quote and page (verdicts unchanged; a documented problem, so never Accept). `AUDITOR_USE_CORRECTIONS=0` excludes them, to measure whether the system catches those errors on its own (Meigs: Table 2 rs864745 P value, Fig 1A y axis. Mathys: S2 columns Y/Z labels swapped). Retraction notices, expressions of concern, commentaries, replies and peer reviews in a folder stay excluded.
2. **Code or data linked only from a folder README, not cited in the paper:** not used. Only public code/data the paper itself cites (rule 5a).
3. **Verdict labels (updated 7 Dec after the organizers' answer on Discussion):** only the rubric labels **Verified / Contradicted / Cannot be assessed**, defined in one place in the code (`auditor/config.py`). Verified = the numbers reproduce (raw data or tables) with no design flaw undermining the claim; always shown with tier + confidence. Contradicted = strict rule. Cannot be assessed = everything else, with a note of what was checked. Overreach is not a label: it goes to Reporting gaps and Questions and lowers confidence. Figure-only evidence: at most Verified with Low confidence, never Contradicted. Claims are extracted atomically (a measured result and a generalization from it are separate claims).
4. **Confirmed by organizers:** judges use their own API keys from env vars (list them in the README); no time or cost limit, but faster and cheaper scores higher; judging papers can come from any field.
5. **Generality:** no code may depend on the 5 starter papers (no hardcoded file names, columns or topics). Everything must work on any paper folder; starter papers are test cases only.

6. **Model (changed 8 Dec):** default is Claude Sonnet 5.5 (`claude-sonnet-5-5`) via the Anthropic API, key in `ANTHROPIC_API_KEY`: same quality as Gemini Flash in our runs, 3-5x faster, similar cost per paper, and testable free with `claude -p` (same model). Gemini stays a supported, documented alternative (tested on 2 papers); Haiku is not recommended (over-cautious, unstable). *Superseded 7 Dec text:* `gemini-3.6-flash` for every step, set in ONE config place (env var override allowed). On 7 Dec the free key could call gemini-3.5-flash, gemini-3.5-flash-lite and gemini-3.6-flash. Stronger models returned quota errors. Probing stopped to save free quota. Tuesday: test flash-lite for the cheap steps with real measurements.
7. **Writeup credits (methods we reimplement, not their code):** statcheck (Nuijten et al. 2016) for p-value recomputation, GRIM (Brown & Heathers 2016) for mean consistency. Plus SciRepro (MIT, code with credit), ScienceAI and FactReview (ideas only).
8. **Fetching cited data and code (8 Dec, rule 5(a)(ii)):** the system finds accession numbers, data DOIs and data/code links in the paper and downloads them only from an allowlist of public data/code repositories (never journal, review or news sites), with per-file and total size caps and timeouts, into a working copy outside the paper folder. Controlled-access or login-only resources are recorded as "cited but not publicly accessible". Fetched files go through the same profiling and checks, and the dossier cites their source URL. Resources found only in a README are listed but not downloaded (Decision 2) unless `AUDITOR_FETCH_FROM_README=1`. Widened 8 Dec (evening): more repositories across fields (Harvard Dataverse, EDI/LTER, PANGAEA, Mendeley Data, BioStudies, ENA API, Hugging Face datasets; login-only ones recorded, never fetched) and direct supplementary FILE links on publisher domains (never their article pages).

Questions were posted on Discussion by Alejandro; verdict labels answered (#3).
