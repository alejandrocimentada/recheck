# 07 - Run plan

## Default model (decided 8 Dec)
Claude Sonnet 5.5 via the Anthropic API (`ANTHROPIC_API_KEY`) is the default provider. Why: the same review quality
as Gemini Flash in our runs, 3-5x faster, a similar cost per paper, and the final version can be tested free with
`claude -p` (same model), while Gemini's free tier covers only about 2 papers a day. Gemini stays a supported,
documented alternative (tested on 2 papers). Haiku is not offered as a recommended option: it was over-cautious and
unstable between runs (1 Verified on 7 Dec, 0 on 8 Dec, on the same paper).

## 9 Dec: final measurement, Sonnet through the real API path (ZenMux, testing only)
Three papers, CancerSEEK first. CancerSEEK is also the recorded demo, so it runs with `--progress`.
```bash
AUDITOR_PROVIDER=anthropic AUDITOR_ANTHROPIC_URL=https://zenmux.ai/api/anthropic/v1/messages AUDITOR_ANTHROPIC_KEY_ENV=ZENMUX_API_KEY AUDITOR_CLAUDE_MODEL=anthropic/claude-sonnet-5.5 AUDITOR_SPEND_CAP_USD=1.50 AUDITOR_SPEND_LOG=.cache/spend/zenmux_spend.json AUDITOR_DEV_CACHE=1 AUDITOR_DEV_CACHE_DIR=.cache/llm_zenmux_sonnet_20261209 python -m auditor run <paper> --out outputs/zenmux_sonnet_20261209 --progress
```
- **Budget:** about $1.13 of ZenMux credit is left; the $1.50 total stop stays and is checked before every request
  (worst case reserved). Never top up. If the stop is reached, report the papers finished.
- **Prices:** the defaults ($2 / $10 per million tokens, the Anthropic list rates for Sonnet 5.5) are used for the
  estimate and the stop.
- **Fresh cache folder** so every paper is a real first pass; time and cost come only from ledgers with
  `measurement_valid: true`.
- **Report:** time and cost per paper, calls, retries; verdicts compared with the `claude -p` run of the same day;
  the four eval numbers below.
- ZenMux is a testing gateway and is disclosed in the Writeup; judges use the official Anthropic endpoint with their own key.

## Quality runs
All 5 starter papers + the generality papers run with `AUDITOR_PROVIDER=claude-cli` (same model, $0), then
`python tests/eval.py <out>`. Their time and cost are not measurements.

Evaluation reports four numbers, kept apart (`python tests/eval.py <run>`):
- **(a) Claims found:** expected claims the run extracted (human-adjudicated pairs count).
- **(b) Strict agreement:** among expected claims with a single acceptable label, how many got exactly that label.
- **(c) Recomputed values:** matched, not comparable (with reasons) and mismatched like-for-like.
- **(d) Contradicted verdicts,** and how many were false accusations.

9 of the 20 expected claims accept either Verified or Cannot be assessed; for them "agreement" only measures
extraction plus no false accusation, so the loose agreement figure is never presented as accuracy.

**8 Dec final `claude -p` run** (`test_outputs/final_claude_20261208`, commit `521b971`): (a) 16/20; (b) 8/11; (c) 32
matched, 10 not comparable, 1 mismatched; (d) 1 Contradicted, false (Meigs C8, adjusted vs crude). After the two fixes
and adjudications A15-A18, rebuilt from its cache (`test_outputs/final_replay_20261208`, no new calls): (a) 18/20;
(b) 10/11; (c) 32 matched, 11 not comparable, 0 mismatched; (d) 0 Contradicted, 0 false. Generality papers: 0
matched, 19 not comparable (13 from Iqbal's unreadable file), 0 Contradicted.
Times per paper in that run (`claude -p`, not measurements): Meigs 80.7 s, CancerSEEK 74.5 s, Strittmatter 81.7 s,
Parsons 74.6 s, Mathys 114.2 s, Gorman 65.0 s, Iqbal 57.3 s.

## Code freeze (8 Dec, evening; re-frozen after the Meigs C8 and coverage fixes)
No more features. Only the final `claude -p` regression on the 7 papers, then the ZenMux Sonnet runs on 3 papers.

**9 Dec, approved by Alejandro during the freeze (report-only, then re-frozen):** (1) fetch follows redirects from a
repository file endpoint to any HTTPS storage host, files only (Douglas 2023: OSF -> Oracle Cloud); (2) missing input
files: data files the code reads that neither the folder nor the cited repository provides become a reporting gap and
a question, cited by script and line (Douglas: `d_data_quality.csv` in 3 scripts, `researcher data.csv`); (3) shorter
dossier.md (each concern once in 5a; one-line pointers in section 3; 5b grouped by kind; dossier.json complete).
Starters rebuilt from `.cache/llm_final_20261208` with `AUDITOR_DEV_CACHE_ONLY=1` (`test_outputs/trim_replay_20261209`,
0 calls): every verdict and recommendation identical to `test_outputs/final_replay_20261208`, eval unchanged.
Douglas (no cache) rebuilt with `tools/rerender_dossier.py`: verdicts and recommendation re-derived and identical.

**9 Dec, final changes before the last freeze (approved by Alejandro):** (1) concise dossier.md by fixed rules
(per claim: verdict, what was checked, one reason, at most 2 concerns; 5a at most ~10 problems ordered data problems
found by code > corrections > serious flags > overreach on core claims > other; the rest counted, full in
dossier.json). Starters rebuilt from cache (`test_outputs/concise_replay_20261209`, 0 calls) and Douglas from its records:
every verdict and recommendation identical, eval identical; dossier.md about 60% of the previous size (CancerSEEK
31.2 KB -> 18.5 KB). (2) `pip install -e .` gives a `recheck` command; `.env.example`; README Quickstart; tested in a
fresh Python 3.12 virtual environment (cached CancerSEEK run byte-identical to the dev run). Final freeze.

## Writeup notes
- **Strittmatter C3:** the folder's data reproduce the allele frequencies, SEs and group sizes, but none of the three
  readings tried reproduces the reported Z = 2.44 / P = 0.014 (we get Z of about 4.85). The paper does not name its
  test, so the values are "not comparable" (never Contradicted) and the dossier asks the authors which test, sample
  size and correction produced them.
- **Iqbal (generality):** supporting information named without a link (S1 Dataset) is not fetched (a PLOS-specific
  URL convention would be needed), and the folder's copy cannot be read in full: a stated limitation.
- **Gorman (generality):** the cited PAL-LTER datasets are found as EDI packages knb-lter-pal.219-221, but EDI refused
  automated public access (HTTP 403); recorded as "cited but not publicly accessible".
- ZenMux was used only for testing, with a $1.50 hard stop.

---

# History: first real full run (Gemini), 8 Dec

**When:** after the free-tier daily quota resets. Google resets it at midnight Pacific time, which is **04:00 DR time** (UTC-4) in December.
**Rule:** one real Gemini run per day. Everything else (plumbing, formats, crashes) ran on a local-model dev provider (since removed, 8 Dec) or the stubbed tests.

## Call budget (free tier: 20 requests per model per day)
| Tier | Model | Calls per paper | 5 papers + collection |
|---|---|---|---|
| main | gemini-3.6-flash (fallback gemini-3.5-flash) | claims 1 + claim-to-evidence 1 + gap follow-up 0-1 + recompute script 1-2 + confirmation 0-2 + order confirmation 0-2 (only when the data show a reversed order) + inference 1 + flaw confirmation 0-2 (only when a serious flaw is flagged on a core claim; design items first; cited page ±1 only, ~3 pages of input) + figures 0-2 (capped) | measured with Claude on 7 Dec: 4-8 per paper, ~30 for 5 papers; worst ~45. We have 40 across the two models: tight |
| cheap | gemini-3.5-flash-lite (fallback gemini-3.6-flash) | OCR only for scanned pages; corrections 0-1 (only when the folder has a correction/erratum); collection summary 1 | ~3-4 |

**Measured 8 Dec:** the daily limit was hit on BOTH main-tier models after only 13 successful calls (Parsons 7, Mathys 6), with many 503 'high demand' errors and timeouts on the way; the ~40-call budget above did not hold. Plan for 2 papers per day on the free tier, or a paid key. The exact quota metric was lost (the ledger cut the 429 text at 200 characters); it now keeps quota errors whole.

**Quota risk:** if the main tier runs out, the remaining papers stop at that step (partial dossiers, reported as such). Run the papers in the usual order so CancerSEEK, the demo paper, is done early.

The quota-retry pause is skipped once a model's daily limit is hit: the run moves straight to the fallback, or stops that step.

## Pre-flight (no Gemini calls)
1. `pytest tests/`: all green (134 tests).
2. Local-model plumbing run on all 5 papers (that dev provider has since been removed): every paper produces a 7-section dossier, with no crash in any step.
3. Empty `.cache/llm/` so no answer from an older prompt version can be reused.
4. `tests/expected.json` is committed and unchanged since the last approved commit. No edits from here until the run is evaluated.

## Run
```bash
AUDITOR_DEV_CACHE=1 python -m auditor run starter/ai-robotix-hackathon/AI_Robotix_Hackathon_Papers --out outputs/real_<date>
python tests/eval.py outputs/real_<date>
```
- **Why the cache is on:** if the run crashes mid-way, the rerun reuses every answer already paid for, so it costs only the missing calls.
- **Measurements:** time and cost are reported only from ledgers with `measurement_valid: true`, meaning first-pass papers with no cache hit. A paper finished on a rerun is labelled as such. Its review is valid, but its time and cost are not.
- **Stop rule:** if both models in a tier report the daily limit, stop and report the partial result. No second run that day.

## Model comparison: Haiku-class on CancerSEEK (ZenMux, testing only)
After the Gemini run is evaluated. One paper, about 4-6 calls.
```bash
AUDITOR_PROVIDER=anthropic AUDITOR_ANTHROPIC_URL=https://zenmux.ai/api/anthropic/v1/messages \
AUDITOR_ANTHROPIC_KEY_ENV=ZENMUX_API_KEY AUDITOR_CLAUDE_MODEL=anthropic/claude-haiku-5.5 \
AUDITOR_CLAUDE_PRICE_IN=0.5 AUDITOR_CLAUDE_PRICE_OUT=2.5 \
AUDITOR_SPEND_CAP_USD=1.50 AUDITOR_SPEND_LOG=.cache/spend/zenmux_spend.json \
AUDITOR_DEV_CACHE=1 AUDITOR_DEV_CACHE_DIR=.cache/llm_zenmux_<date> \
python -m auditor run starter/ai-robotix-hackathon/AI_Robotix_Hackathon_Papers/02_Cohen_2018_CancerSEEK --out outputs/zenmux_haiku_<date>
python tests/eval.py outputs/zenmux_haiku_<date>
```
- **Cost:** the last Haiku run was 6 calls, about $0.09 at the conservative prices above. The hard stop is $1.50 total ZenMux spend (about $0.30 used so far), checked before every request. Never top up.
- **Fresh cache folder:** so the run uses the current prompts (required `application_claims`, temperature 0) and is a real first pass.
- **Compare** with the same paper on Gemini (today's run), Sonnet via `claude -p` and Sonnet via ZenMux: claims extracted (is an application claim present?), verdicts, agreement with expected.json, Contradicted verdicts, number-guard removals, calls, time and cost.
- ZenMux is a testing gateway and is disclosed in the Writeup; judges use the official Anthropic endpoint with their own key.

## After the run
- Show Alejandro the CancerSEEK dossier first, then the eval's four numbers (claims found, strict agreement, recomputed values, Contradicted and false), the full list of Contradicted verdicts for his review, flags, time and cost.
- No hand-editing of outputs. Fixes go into the code and are evaluated on the next day's run.
