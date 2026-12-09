"""Single place for every tunable setting. Override any of them with env vars."""
import os

# ---- Models: set ONLY here (Decision 6, fallback + cheap tier approved 7 Dec) ----
# Two tiers. "main" for steps where quality decides the score (claims, recompute script, inference, figures);
# "cheap" for mapping/plan, OCR and the collection summary. Each tier has a fallback, used for ONE call only
# after PRIMARY_ATTEMPTS failed tries (overload/timeout) or when the model's daily quota is exhausted.
MODEL = os.environ.get("AUDITOR_MODEL", "gemini-3.6-flash")
FALLBACK_MODEL = os.environ.get("AUDITOR_FALLBACK_MODEL", "gemini-3.5-flash")
CHEAP_MODEL = os.environ.get("AUDITOR_CHEAP_MODEL", "gemini-3.5-flash-lite")
CHEAP_FALLBACK_MODEL = os.environ.get("AUDITOR_CHEAP_FALLBACK_MODEL", MODEL)
MODEL_CHAINS = {"main": [MODEL, FALLBACK_MODEL], "cheap": [CHEAP_MODEL, CHEAP_FALLBACK_MODEL]}
PRIMARY_ATTEMPTS = 3            # 1 try + 2 retries on the first model of the chain

# ---- Provider (decided 8 Dec): "anthropic" (Claude Sonnet via the Anthropic API, ANTHROPIC_API_KEY) is the default:
# same review quality as Gemini Flash in our runs, 3-5x faster, similar cost per paper, and the final version can be
# tested for free with claude -p (same model). "gemini" (GEMINI_API_KEY) is a supported, documented alternative.
PROVIDER = os.environ.get("AUDITOR_PROVIDER", "anthropic")

# ---- Claude. "anthropic" = real Anthropic API (ANTHROPIC_API_KEY), a full provider for judges.
# "claude-cli" = DEV ONLY: Claude Code headless (claude -p) on the developer's subscription, to compare models at $0.
# It runs with our system prompt, no tools, no settings/MCP/skills, from a scratch folder, sessions not saved;
# its ledger is marked not a measurement (cost shown is Claude Code's API-equivalent estimate).
CLAUDE_MODEL = os.environ.get("AUDITOR_CLAUDE_MODEL", "claude-sonnet-5-5")
CLAUDE_CHEAP_MODEL = os.environ.get("AUDITOR_CLAUDE_CHEAP_MODEL", CLAUDE_MODEL)
CLAUDE_CHAINS = {"main": CLAUDE_MODEL, "cheap": CLAUDE_CHEAP_MODEL}
# Which env var holds the key. Judges: ANTHROPIC_API_KEY on the official endpoint. Testing through an
# Anthropic-compatible gateway only changes the URL and this variable (e.g. ZENMUX_API_KEY); the request code is the same.
ANTHROPIC_API_KEY_ENV = os.environ.get("AUDITOR_ANTHROPIC_KEY_ENV", "ANTHROPIC_API_KEY")
# Optional hard spending stop for the Anthropic provider (USD, across runs; empty = no cap). Before each call the
# worst case (input estimate at the input price + max_tokens at the output price) must fit under the cap.
SPEND_CAP_USD = os.environ.get("AUDITOR_SPEND_CAP_USD", "")
SPEND_LOG = os.environ.get("AUDITOR_SPEND_LOG", ".cache/spend/anthropic_spend.json")
ANTHROPIC_URL = os.environ.get("AUDITOR_ANTHROPIC_URL", "https://api.anthropic.com/v1/messages")
ANTHROPIC_VERSION = "2023-06-01"
CLAUDE_MAX_TOKENS = int(os.environ.get("AUDITOR_CLAUDE_MAX_TOKENS", "16000"))
CLAUDE_CLI_TIMEOUT_S = int(os.environ.get("AUDITOR_CLAUDE_CLI_TIMEOUT", "600"))
# Prices per 1M tokens for the Anthropic API provider, used for the cost estimate and the spend stop. Defaults are
# the Anthropic list rates for claude-sonnet-5-5 ($2 in / $10 out); set both when you change AUDITOR_CLAUDE_MODEL.
CLAUDE_PRICE_IN_PER_M = os.environ.get("AUDITOR_CLAUDE_PRICE_IN", "2.0")
CLAUDE_PRICE_OUT_PER_M = os.environ.get("AUDITOR_CLAUDE_PRICE_OUT", "10.0")
DEV_PROVIDERS = {"claude-cli"}
# Progress mode (--progress): one plain-English line per finished step. Display only; results are identical.
PROGRESS = os.environ.get("AUDITOR_PROGRESS", "0") == "1"
API_KEY_ENV = "GEMINI_API_KEY"

# Price per 1M tokens, USD, used only for the cost estimate in the ledger.
# Default = Gemini 3.6 Flash standard rate ($1.50 in / $7.50 out; thinking tokens billed as output).
PRICE_IN_PER_M = float(os.environ.get("AUDITOR_PRICE_IN", "1.50"))
PRICE_OUT_PER_M = float(os.environ.get("AUDITOR_PRICE_OUT", "7.50"))

# ---- Rate limits and retries ----
MAX_CONCURRENCY = int(os.environ.get("AUDITOR_CONCURRENCY", "4"))        # parallel model calls
PARALLEL_PAPERS = int(os.environ.get("AUDITOR_PARALLEL_PAPERS", "1"))     # 1 for free tier; raise with paid keys
MAX_RETRIES = int(os.environ.get("AUDITOR_MAX_RETRIES", "5"))   # total retries per call (primary + fallback)
BACKOFF_BASE_S = 4.0          # wait 4, 8, 16, ... seconds on 429/503
BACKOFF_MAX_S = 30.0
# Per-step cut for one API call (Anthropic and Gemini). Sized at >= 4x the longest Claude call seen per step in the
# 8 Dec ledgers (inference 64 s, claims 37 s, analysis 37 s, reproduce 17 s, others <= 15 s); Gemini's longest was
# 85 s (inference). A cut call may still be billed, so the cut must sit well above real durations.
# AUDITOR_CALL_TIMEOUT, if set, overrides every step.
CALL_TIMEOUT_BY_STEP = {"1_claims": 240, "3_5_analysis": 240, "6_reproduce": 180, "7_inference": 300}
CALL_TIMEOUT_DEFAULT_S = 120
CALL_TIMEOUT_OVERRIDE = os.environ.get("AUDITOR_CALL_TIMEOUT")
TIMEOUT_RETRIES = int(os.environ.get("AUDITOR_TIMEOUT_RETRIES", "1"))   # a cut call is retried at most this often


def call_timeout(step: str) -> int:
    if CALL_TIMEOUT_OVERRIDE:
        return int(CALL_TIMEOUT_OVERRIDE)
    return CALL_TIMEOUT_BY_STEP.get(step, CALL_TIMEOUT_DEFAULT_S)

# ---- Development cache: OFF by default. Never used for reported time/cost measurements. ----
DEV_CACHE = os.environ.get("AUDITOR_DEV_CACHE", "0") == "1"
DEV_CACHE_DIR = os.environ.get("AUDITOR_DEV_CACHE_DIR", ".cache/llm")
# Development only: with the dev cache, a cache miss fails instead of calling the model (rebuilds with no new calls)
DEV_CACHE_ONLY = os.environ.get("AUDITOR_DEV_CACHE_ONLY", "0") == "1"

# ---- Never fail a paper ----
STEP_TIMEOUT_S = int(os.environ.get("AUDITOR_STEP_TIMEOUT", "600"))
RUN_PYTHON_TIMEOUT_S = 60
RUN_CODE_TIMEOUT_S = int(os.environ.get("AUDITOR_CODE_TIMEOUT", "120"))   # per author script
RUN_OUTPUT_CAP_CHARS = 12000
MAX_FILE_BYTES_FULL = 50 * 1024 * 1024     # bigger data files are sampled
SAMPLE_ROWS = 5000
MAX_OCR_PAGES = 40
MAX_FIGURE_CALLS = int(os.environ.get("AUDITOR_MAX_FIGURE_CALLS", "2"))   # vision calls per paper (core claims first)
OCR_MIN_CHARS = 200                         # a page with less text and images is treated as scanned

# ---- Corrections/errata in the paper folder: evidence (rule 5a). 0 = exclude them, to measure whether the system
# catches the corrected errors on its own. ----
USE_CORRECTIONS = os.environ.get("AUDITOR_USE_CORRECTIONS", "1") == "1"

# ---- Fetch cited data/code (rule 5(a)(ii)); allowlisted repository hosts only (fetch.py) ----
FETCH = os.environ.get("AUDITOR_FETCH", "1") == "1"
FETCH_DIR = os.environ.get("AUDITOR_FETCH_DIR", ".cache/fetched")      # working copies, outside every paper folder
FETCH_MAX_FILE_MB = float(os.environ.get("AUDITOR_FETCH_MAX_FILE_MB", "200"))
FETCH_MAX_TOTAL_MB = float(os.environ.get("AUDITOR_FETCH_MAX_TOTAL_MB", "500"))   # per paper
FETCH_MAX_FILES = int(os.environ.get("AUDITOR_FETCH_MAX_FILES", "20"))           # per cited resource
FETCH_TIMEOUT_S = float(os.environ.get("AUDITOR_FETCH_TIMEOUT", "60"))
FETCH_FROM_README = os.environ.get("AUDITOR_FETCH_FROM_README", "0") == "1"      # decision 12-07: paper-cited only
RUN_FETCHED_CODE = os.environ.get("AUDITOR_RUN_FETCHED_CODE", "0") == "1"   # downloaded code is never run by default

# ---- Claims ----
MIN_CLAIMS, MAX_CLAIMS = 5, 8          # findings (core before secondary)
MAX_APPLICATION_CLAIMS = 2              # application/implication claims, a separate cap added on top

# ---- Verdict labels: defined ONLY here ----
# Organizers' answer on Discussion (7 Dec): use only the rubric labels.
# There is no "partial" label: overreach goes to Reporting gaps / Questions and lowers confidence.
VERIFIED = "verified"
CONTRADICTED = "contradicted"
CANNOT = "cannot"

LABELS = {
    VERIFIED: "Verified",
    CONTRADICTED: "Contradicted",
    CANNOT: "Cannot be assessed",
}

# ---- Evidence tiers (01-validate, section 4) ----
TIERS = {
    1: "Recomputed from raw / participant-level data",
    2: "Recomputed from summary / supplementary tables",
    3: "Internal consistency only",
    4: "Text only (or figure only)",
}
