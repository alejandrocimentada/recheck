"""Progress mode (--progress, default off): one plain-English line per step as it finishes, for watching a run live.
Reads the review state only; it never changes it, so results are identical with or without it."""
from __future__ import annotations

from collections import Counter

from . import config


def _n(k: int, word: str) -> str:
    return f"{k} {word}" + ("" if k == 1 else "s")


def _ingest(S):
    ing = S.get("ing") or {}
    files = len(ing.get("inventory") or [])
    docs = len(ing.get("docs") or [])
    corr = len(ing.get("corrections") or [])
    extra = f", {_n(corr, 'correction')} from the authors/publisher" if corr else ""
    return f"Read the folder: {_n(docs, 'document')}, {_n(files, 'file')} in total{extra}."


def _ocr(S):
    k = len(S.get("ocr_pages") or [])
    return f"Transcribed {_n(k, 'scanned page')}." if k else None


def _fetch(S):
    res = (S.get("fetch") or {}).get("resources") or []
    if not res:
        return "The paper cites no public data or code repository."
    st = [r.get("status") or "" for r in res]
    got = [r for r in res if r.get("status") == "downloaded"]
    files = sum(len(r.get("files") or []) for r in got)
    parts = [f"downloaded {len(got)} ({_n(files, 'file')})"] if got else []
    closed = sum("not publicly accessible" in x for x in st)
    readme = sum(x.startswith("cited only in the README") for x in st)
    for k, words in ((closed, "not publicly accessible"), (readme, "cited only in the README, so not used"),
                     (len(res) - len(got) - closed - readme, "could not be downloaded")):
        if k:
            parts.append(f"{k} {words}")
    return f"Found {_n(len(res), 'cited data/code resource')}: " + "; ".join(parts or ["none downloaded"]) + "."


def _claims(S):
    kept = len(S.get("claims") or [])
    dropped = S.get("claims_dropped") or []
    not_verbatim = sum(1 for c in dropped if "verbatim" in (c.get("reason") or ""))
    over = len(S.get("claims_over_limit") or [])
    s = f"Extracted {_n(kept, 'claim')}, each quote found word for word in the paper"
    if not_verbatim:
        s += f"; {not_verbatim} discarded because the quote was not in the paper"
    if over:
        s += f"; {over} over the claim limit"
    return s + "."


def _analysis(S):
    k = len(S.get("numbers") or [])
    plan = S.get("plan") or {}
    files = {f for p in plan.values() for f in (p.get("data_files") or [])} if isinstance(plan, dict) else set()
    return f"Found {_n(k, 'reported number')} behind the claims, and {_n(len(files), 'data file')} to check them against."


def _checks(S):
    ch = S.get("checks") or []
    if not ch:
        return "Statistical consistency checks: nothing checkable (no complete test statistics, intervals or counts)."
    c = Counter(x.get("result") for x in ch)
    bad = c.get("inconsistent", 0)
    return (f"Checked {_n(len(ch), 'number')} for internal consistency: {c.get('pass', 0)} consistent"
            + (f", {bad} inconsistent" if bad else "") + (f", {c['ambiguous']} ambiguous" if c.get("ambiguous") else "") + ".")


def _reproduce(S):
    runs = S.get("runs") or []
    if not runs:
        return "Recomputation: no value could be recomputed from the folder's data."
    match = sum(1 for r in runs if r.get("match") is True)
    differ = sum(1 for r in runs if r.get("match") is False and r.get("aligned"))
    unlike = sum(1 for r in runs if r.get("match") is False and not r.get("aligned"))
    other = len(runs) - match - differ - unlike
    s = f"Recomputed {_n(len(runs), 'value')} from the data: {match} match the paper"
    if differ:
        s += f", {differ} differ"
    if unlike:
        s += f", {unlike} not comparable (the data hold a different population or denominator)"
    if other:
        s += f", {other} could not be compared"
    return s + "."


def _errata(S):
    e = S.get("errata")
    if not e or not e.get("docs"):
        return None
    return f"Read the correction: {_n(len(e.get('changes') or []), 'change')} to the reviewed claims, each quoted."


def _inference(S):
    inf = S.get("inference") or {}
    pts = [p for v in inf.values() if isinstance(v, dict) for p in (v.get("points") or [])]
    concerns = sum(1 for p in pts if p.get("status") == "concern")
    return f"Checked the reasoning behind {_n(len(inf), 'claim')}: {_n(concerns, 'concern')} raised."


def _figures(S):
    k = len(S.get("figures") or {})
    return f"Read {_n(k, 'figure')}." if k else None


def _guard(S):
    k = len(S.get("number_guard_removed") or [])
    return (f"Number guard: removed {_n(k, 'sentence')} with a number not found in its quote." if k
            else "Number guard: every number in the written text matches its quote.")


def _verdict(S):
    v = Counter(x.get("label") for x in (S.get("verdicts") or []))
    parts = [f"{v[k]} {k}" for k in ("Verified", "Contradicted", "Cannot be assessed") if v.get(k)]
    rec = S.get("recommendation") or {}
    tail = f" Recommendation: {rec['recommendation']} (confidence {rec.get('confidence')})." if rec.get("recommendation") else ""
    return "Verdicts: " + (", ".join(parts) if parts else "none") + "." + tail


LINES = {
    "0_ingest": _ingest, "0_ocr": _ocr, "0b_fetch": _fetch, "1_claims": _claims, "1_claims_retry": _claims,
    "3_5_analysis": _analysis, "4_checks": _checks, "6_reproduce": _reproduce, "1b_errata": _errata,
    "7_inference": _inference, "8_figures": _figures, "8b_number_guard": _guard, "9_verdict": _verdict,
}


def line(S: dict, step: str, ok: bool, seconds: float) -> str | None:
    """The progress line for a finished step, or None when there is nothing worth saying."""
    if not ok:
        return f"{step}: this step failed; the review continues without it ({seconds:.0f} s)."
    fn = LINES.get(step)
    if fn is None:
        return None
    try:
        text = fn(S)
    except Exception:  # noqa: BLE001  progress must never break a review
        return None
    return f"{text} ({seconds:.0f} s)" if text else None


def report(S: dict, step: str, ok: bool, seconds: float) -> None:
    if not config.PROGRESS:
        return
    text = line(S, step, ok, seconds)
    if text:
        print(f"  [{S.get('paper_id', '')}] {text}", flush=True)
