# 02 - Understand the problem (rev. 2)

Scope note: this research covers peer review and reproducibility in general. Per rule 5b and Decision 5, nothing here concerns the five starter papers, and none of it enters the system's prompts or code.

**Sourcing rule (same as for the papers):** every number has its URL and the exact supporting sentence, quoted verbatim from the source we actually read. Numbers we could not read verbatim are **not** used in the pitch until verified by hand (see the list at the end).

## Who faces it
- **Peer reviewers** (unpaid experts): asked to judge whether evidence supports claims, usually without time to re-run anything.
- **Journal editors**: decide Accept/Revise/Reject based on reviews that rarely point to exact evidence.
- **Readers and research-integrity staff** (scientists, funders, clinicians): build on published results that may not reproduce.

## How much review work, and what it costs
- **Over 100 million hours of reviewing in 2020.** Aczel, Szaszi & Holcombe (2021), abstract: *"We found that the total time reviewers globally worked on peer reviews was over 100 million hours in 2020, equivalent to over 15 thousand years."* https://pmc.ncbi.nlm.nih.gov/articles/PMC8591820 (verbatim via Europe PMC API, PMID 34776003)
- **About 68.5 million hours a year reviewing** (earlier estimate). Clarivate/Publons press release: *"Each year, across the globe, researchers spend roughly 68.5 million hours reviewing."* https://clarivate.com/news/publons-release-inaugural-global-state-of-peer-review-report/ (primary report: https://clarivate.com/wp-content/uploads/dlm_uploads/2022/08/Publons-Global-State-Of-Peer-Review-2018.pdf). Verified by hand by Alejandro.
- **The load is concentrated: about 10% of reviewers handle about 50% of reviews.** Secondary source citing the Publons 2018 report: https://www.ncbi.nlm.nih.gov/pmc/articles/PMC7029384/. Verified by hand by Alejandro; use as "per Publons 2018, cited in PMC7029384".
- **Over $1.5B of US reviewers' time.** Same abstract: *"The estimated monetary value of the time US-based reviewers spent on reviews was over 1.5 billion USD in 2020. For China-based reviewers, the estimate is over 600 million USD, and for UK-based, close to 400 million USD."* The authors also write: *"By design, our results are very likely to be under-estimates as they reflect only a portion of the total number of journals worldwide."* (same URL)
- **About $28B a year spent on irreproducible preclinical research in the US.** Freedman, Cockburn & Simcoe (2015), abstract: *"An analysis of past studies indicates that the cumulative (total) prevalence of irreproducible preclinical research exceeds 50%, resulting in approximately US$28,000,000,000 (US$28B)/year spent on preclinical research that is not reproducible-in the United States alone."* https://pubmed.ncbi.nlm.nih.gov/26057340/ (verbatim via Europe PMC API, PMC4461318)

- **More than 70% of researchers have failed to reproduce someone else's work.** Baker (2016), Nature 533:452, survey of 1,576 researchers: *"More than 70% of researchers have tried and failed to reproduce another scientist's experiments"* https://www.nature.com/polopoly_fs/1.19970%21/menu/main/topColumns/topLeftColumn/pdf/533452a.pdf. Verified by hand by Alejandro.

## Errors slip through review, and they can be checked without the data
- **Half of papers have at least one inconsistent p-value, and 1 in 8 has a grossly inconsistent one.** Nuijten et al. (2016), abstract: *"This study documents reporting errors in a sample of over 250,000 p-values reported in eight major psychology journals from 1985 until 2013, using the new R package "statcheck.""* ... *"In line with earlier research, we found that half of all published psychology papers that use NHST contained at least one p-value that was inconsistent with its test statistic and degrees of freedom. One in eight papers contained a grossly inconsistent p-value that may have affected the statistical conclusion."* ... *"The prevalence of gross inconsistencies was higher in p-values reported as significant than in p-values reported as nonsignificant."* https://pmc.ncbi.nlm.nih.gov/articles/PMC5101263 (verbatim via Europe PMC API, PMID 26497820)
- The same abstract recommends tools like ours: *"...and to use statcheck to flag possible inconsistencies in one's own manuscript or during the review process."* (same URL)
- **About half of the papers that could be tested had an impossible mean (GRIM).** Brown & Heathers (2016): *"Of the subset of articles that were amenable to testing with the GRIM technique (N = 71), around half (N = 36; 50.7%)..."* https://peerj.com/preprints/2064.pdf. Verified by hand by Alejandro.
- These are exactly the paper-internal checks in our design (01-validate, section 3). They need no raw data, yet they're not part of a standard review.
- **How often reviewers open the data or code: unknown.** No survey we found reports it, and we don't assume a number.

## Existing solutions and what each is missing
| Solution | What it does (sourced) | What's missing |
|---|---|---|
| Human peer review | Expert judgment, ~100M hours/year (above) | No time to re-run analyses. Reviews rarely cite exact evidence |
| statcheck | Recomputes p-values from test statistic and df (Nuijten abstract, above) | Built for a fixed reporting style in psychology. No claim-level verdict, no dossier |
| GRIM test | Checks whether a reported mean is possible given n; found impossible means in 36 of 71 testable articles (above) | One check type, manual inputs, no dossier |
| Image-integrity tools (Proofig, ImageTwin) | Image duplication/manipulation screening | Images only. Don't judge whether claims are supported (vendor description, secondary source; see verify list) |
| Generic LLM reviewers | Write review-style text. Survey (arXiv 2501.10326, s. 8.1): *"LLMs tend to provide out-of-scope comments because their reviews are often generic rather than tailored"*, and *"they are not yet capable of critically evaluating core elements such as originality and soundness"* https://arxiv.org/html/2501.10326v2 | Generic, weak on soundness. No pointer to evidence |
| AI vs human reviewers | arXiv 2605.20668: *"a single AI reviewer recovers 27.1% of a human reviewer's items (versus 25.8% recovered by another human)"* https://arxiv.org/html/2605.20668v1 | Complement, not a substitute. Doesn't recompute results |
| Black Spatula Project | *"an open initiative to investigate the potential of large language models (LLMs) to identify errors in scientific papers"* https://the-black-spatula-project.github.io | Community research effort, not a per-paper reproducibility dossier. Researchers caution that simple LLM proofing efforts *"might flag a lot of small, inconsequential, or even completely-made-up mistakes"* (Nicola Jones, QSpace, https://qspace.fqxi.org/articles/280/the-ai-paper-proofers) |
| YesNoError | heise: *"YesNoError claims to have agents that work with OpenAI's o1 and are trained using synthetic data to find specific types of errors – such as calculation errors."* https://heise.de/-10321469 | Self-reported claims, no independent benchmark found. No re-run of the paper's data, no stated citation standard |
| Research prototypes (SciRepro, ScienceAI, FactReview) | Reproduce code, extract traceable values, judge claims with rules (00-brief, references-process.md) | Separate pieces, each covers one part. Not one dossier for any paper folder |

(The ~10% false-alarm figure for Black Spatula has been **removed**: it appears only second-hand, in heise citing a Nature report we couldn't read.)

## The gap
No tool combines all four: (1) recompute from the data that's provided, (2) run field-agnostic consistency checks when no data is provided, (3) cite every finding to an exact page/table/file:line with a verified quote, and (4) honestly say "Cannot be assessed" instead of guessing.

## Still to verify by hand (not used until verified)
| Figure | Source to check |
|---|---|
| Median 5 h per review; median 16.4 days turnaround | Publons 2018 report (link above) |
| Irreproducibility 53% (range 18-89%, $10-50B); causes: materials 36%, design 28%, analysis 26% | Nature news on Freedman 2015: https://www.nature.com/articles/nature.2015.17711 |
| Proofig/ImageTwin used by publishers | vendor sites (proofig.com, imagetwin.ai) |

## Credits for the Writeup (methods reimplemented, not their code)
- statcheck: Nuijten et al. (2016), p-value recomputation from test statistics.
- GRIM: Brown & Heathers, mean-consistency test.
