English · [Español](README.es.md)

# Recheck

**Every verdict shows its work.**

Recheck reviews a paper folder (paper, data, supplements, code), recomputes what it can from the authors' own files,
and writes a review dossier in which every finding cites a page, quote, table, file or column.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[Quick Start](#quick-start) · [What you get](#what-you-get) · [How it works](#how-it-works) · [How we measured it](#how-we-measured-it) · [Docs](docs/how-recheck-works.md)

## What it does

| Step | What happens |
|---|---|
| **Reads** | The PDF page by page, every data file (CSV, Excel, R, SAS, Stata, Parquet...), supplements and code; public data the paper cites is fetched from allowlisted repositories |
| **Extracts claims** | The main claims as atomic findings; every quote is checked verbatim against the paper in code |
| **Recomputes** | Model-written scripts run in a separate process on a copy of the data; results are compared with the paper rounding-aware |
| **Judges** | Fixed rules in code, never the model; Contradicted needs an independent second recomputation that confirms the mismatch |
| **Reports** | A 7-section dossier per paper, plus a collection summary for a folder of papers |

## Quick Start

1. **Install** (Windows, macOS or Linux; from the Recheck folder, ideally in a virtual environment):
   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -e .
   ```
2. **Add your key:** copy `.env.example` to `.env` and put your Anthropic API key after `ANTHROPIC_API_KEY=`.
   ```bash
   cp .env.example .env             # Windows: copy .env.example .env
   ```
3. **Run:**
   ```bash
   recheck run <paper_folder> --out <output_folder> --progress
   ```

`<paper_folder>` is one paper, or a folder of paper folders (then `collection_summary.md` is written too):

```
my_paper/
  paper.pdf
  README.md
  data/          (optional)
  supplements/   (optional)
```

Example: `recheck run papers/02_Cohen_2018_CancerSEEK --out outputs/cancerseek --progress`

## What you get

One folder per paper in `<output_folder>`:
- `dossier.md`: the review in 7 sections: 1 Summary, 2 Main claims, 3 Evidence check (Verified / Contradicted /
  Cannot be assessed, with the evidence tier), 4 Data and code check, 5 Reporting gaps and missing information,
  6 Questions for the authors, 7 Recommendation (Accept / Minor / Major revision / Reject, with the rule used).
- `dossier.json`: the same content in full; `records.json`: every intermediate result; `ledger.json`: every model
  call with tokens, time and cost.

## How it works

```
ingest -> claims -> claim-to-evidence plan -> checks -> recompute (+ authors' code) -> inference & figures
       -> number guard -> verdicts (rules) -> dossier
```

The model extracts claims, plans recomputations and writes the scripts; code checks every quote, runs the scripts,
guards that each recomputation matches the paper's population, removes any model-written number it cannot trace,
and applies the decision rules. Details: [docs/how-recheck-works.md](docs/how-recheck-works.md) (pipeline, decision
rules, evaluation) and [docs/settings.md](docs/settings.md) (environment variables, providers).

## How we measured it

While building Recheck, we used the five competition papers as a test set. Before the first run, an AI agent read them and wrote down 20 main claims, each with the verdict it expected (`tests/expected.json`). I adjudicated the unclear cases. After every change to the system, we ran it again on the same five papers and compared its output with that reference using four indicators (`python tests/eval.py <run>`):

| Indicator | What it measures | Final value |
|---|---|---|
| Claims found | How many of the 20 reference claims Recheck extracted | 18 of 20 |
| Strict agreement | Among the claims found with an unambiguous expected label, how many got exactly that label | 10 of 10 |
| Recomputed values | Numbers recomputed from the data and compared with the paper | 32 matched, 11 not comparable, 0 mismatched |
| False Contradicted | Verdicts that wrongly accused a paper | 0 |

Because the reference was written by another AI, these indicators are a consistency check, not ground truth.

**Run time and cost.** Real API runs with Claude Sonnet 5.5 (`claude-sonnet-5-5`; logged by the gateway as `anthropic/claude-sonnet-5.5`) for every step, sent through ZenMux, an Anthropic-compatible gateway, with the same code and settings as the default provider (from each run's `ledger.json`):
- **CancerSEEK (Cohen 2018):** 83.5 s · 6 model calls · $0.31 (figure reading skipped by the test spend cap)
- **Meigs (2008):** 87.6 s · 8 model calls · $0.31 (complete)
- **Strittmatter (1993):** partial; two steps were skipped by the test spend cap, so it is not reported as a measurement.
- **Per collection:** papers are reviewed one at a time by default, so time and cost add up per paper: the two runs above together took 171.1 s and $0.62.

The spend cap (`AUDITOR_SPEND_CAP_USD`) is off by default; it was set to $1.50 only for these test runs.

**What went wrong along the way.** Two false accusations we caught and fixed during development are documented in [docs/failure-case.md](docs/failure-case.md).

## Limitations

These are the main limits to keep in mind:
- Recheck checks what the folder makes checkable: claims in papers without data mostly end as Cannot be assessed.
- The same paper can give different outputs on repeated runs, because the model's answers vary.
- Model-written scripts run in a separate process with a timeout, not in a security sandbox. Only run Recheck on folders you trust.
- Cited data is fetched only from public repositories that allow automated download; controlled-access data is listed, not fetched.
- Figures are read visually and give approximate values; they never produce a Contradicted verdict.

More detail: [docs/how-recheck-works.md](docs/how-recheck-works.md#10-limitations-in-full).

## Credits

Built for the AI Robotix Hackathon (December 2026) with Claude Code.
- **Methods reimplemented (no code copied):** statcheck (Nuijten et al., 2016) and GRIM (Brown & Heathers, 2016).
- **Ideas built on (no code copied):** [SciRepro](https://github.com/SajalDasShovon/SciRepro), [ScienceAI](https://github.com/eliaswestonfarber/scienceai) and [FactReview](https://github.com/DEFENSE-SEU/FactReview).

## License

[MIT](LICENSE) © 2026 Alejandro Cimentada
