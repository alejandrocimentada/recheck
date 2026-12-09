# Settings

Recheck reads its settings from environment variables. `.env` is read from the current folder, then from the
Recheck folder; a variable already set in the environment wins.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | (required for the default provider) | Anthropic API key |
| `AUDITOR_PROVIDER` | `anthropic` | Model provider, see below |
| `AUDITOR_CLAUDE_MODEL` | `claude-sonnet-5-5` | Model for every step with the default provider |
| `AUDITOR_CLAUDE_PRICE_IN` / `_OUT` | `2.0` / `10.0` | USD per million tokens (Anthropic list rates for Sonnet 5.5), for the cost estimate and the spend stop |
| `AUDITOR_SPEND_CAP_USD` | (off) | Hard spending stop, checked before every request with the worst case reserved; a refused step is reported as failed and the review continues |
| `AUDITOR_PARALLEL_PAPERS` | `1` | Papers reviewed at the same time (also `--parallel-papers`) |
| `AUDITOR_CONCURRENCY` | `4` | Model calls in flight at once |
| `AUDITOR_CALL_TIMEOUT` | per step | Seconds before a slow API call is cut. Default per step: claims and analysis 240, reproduce 180, inference 300, others 120 (at least 4x the longest Claude call measured). Setting it overrides every step |
| `AUDITOR_TIMEOUT_RETRIES` | `1` | How often a cut call is retried; a cut call may still be billed |
| `AUDITOR_MAX_RETRIES` | `5` | Retries per call (primary + fallback) |
| `AUDITOR_STEP_TIMEOUT` | `600` | Seconds per pipeline step |
| `AUDITOR_CODE_TIMEOUT` | `120` | Seconds each of the authors' scripts may run (recompute scripts: fixed 60 s) |
| `AUDITOR_MAX_FIGURE_CALLS` | `2` | Figure reads per paper |
| `AUDITOR_FETCH` | `1` | Download the public data/code the paper cites (allowlisted repositories only) |
| `AUDITOR_FETCH_DIR` | `.cache/fetched` | Working copies with downloaded files (never inside a paper folder) |
| `AUDITOR_FETCH_MAX_FILE_MB` / `AUDITOR_FETCH_MAX_TOTAL_MB` | `200` / `500` | Size limits per file and per paper |
| `AUDITOR_FETCH_MAX_FILES` / `AUDITOR_FETCH_TIMEOUT` | `20` / `60` | Files per cited resource; seconds per request |
| `AUDITOR_FETCH_FROM_README` | `0` | Also download resources cited only in the folder's README |
| `AUDITOR_RUN_FETCHED_CODE` | `0` | Run downloaded code like the folder's own scripts (off: code from the internet is listed but never executed) |
| `AUDITOR_USE_CORRECTIONS` | `1` | Use corrections/errata in the folder as evidence; `0` excludes them (to test whether the system finds those errors itself) |
| `AUDITOR_DEV_CACHE` | `0` | Development only: reuse saved answers for identical prompts. Any run that uses it is marked `measurement_valid: false` |
| `AUDITOR_DEV_CACHE_ONLY` | `0` | Development only: with the dev cache, a cache miss fails instead of calling the model (rebuilds a run with no new calls). `tools/rerender_dossier.py` rebuilds a run that has no cache from its saved records and stops if any verdict or the recommendation would change |

## Providers

| `AUDITOR_PROVIDER` | Use | Settings |
|---|---|---|
| `anthropic` | **Default; the submitted configuration.** Claude Sonnet 5.5 via the Anthropic Messages API (structured JSON output) | `ANTHROPIC_API_KEY` (or the variable named in `AUDITOR_ANTHROPIC_KEY_ENV`), `AUDITOR_CLAUDE_MODEL`, `AUDITOR_CLAUDE_CHEAP_MODEL` (default: same model), `AUDITOR_ANTHROPIC_URL`, `AUDITOR_CLAUDE_MAX_TOKENS`, `AUDITOR_CLAUDE_PRICE_IN`/`_OUT`, `AUDITOR_SPEND_CAP_USD`, `AUDITOR_SPEND_LOG` |
| `claude-cli` | Development only: Claude Code headless (`claude -p`), the same Sonnet model on a subscription, for free quality runs; no tools, no settings, sessions not saved | `AUDITOR_CLAUDE_MODEL`, `AUDITOR_CLAUDE_CLI_TIMEOUT` |

Experimental: a Gemini provider exists but was not evaluated on the final version.

The development provider (`claude-cli`) is bannered in the dossier and never used for reported results. The real
API runs in the README's Results went through a third-party Anthropic-compatible gateway (ZenMux:
`AUDITOR_ANTHROPIC_URL` and `AUDITOR_ANTHROPIC_KEY_ENV`) with a $1.50 spend cap set for testing; judges use the
official endpoint with their own key, and the cap is off by default.

## Command line

```
recheck run <paper_folder> --out <output_folder> [--progress] [--parallel-papers N]
```

`--progress` prints one plain-English line per step as it finishes; it only displays, results are identical.
`python -m auditor run ...` works the same without installing the command.
