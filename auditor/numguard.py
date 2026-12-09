"""Numbers in text: what a claim states, which targets are the claim's own, and the number guard for model-written text.

Rules (fixed, in code):
- A claim's numbers are the numbers in its verbatim quote (figure/table/reference labels excluded).
- A recompute target belongs to a claim only if every number in its reported value is one of the claim's numbers;
  other targets (e.g. cohort description) are context and never decide the claim's verdict.
- Number guard: every number in model-written text (concerns, summary, questions) must appear in its cited quote(s)
  or in a computed result; a sentence carrying an untraced number is removed (and logged).
"""
from __future__ import annotations

import re

_NUM = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?")
_LABEL_BEFORE = re.compile(r"(?:fig(?:ure)?s?\.?|tables?|supplementary|ref(?:erence)?s?\.?|eq(?:uation)?\.?|"
                           r"section|chapter|page|p\.|pp\.|stage|grade|type|step|phase|n[oº]\.)\s*$", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'])")
_CI = re.compile(r"95\s*%\s*(?:CI|confidence)", re.I)


def _val(m: re.Match) -> float:
    return float(m.group(1).replace(",", "") + ("." + m.group(2) if m.group(2) else ""))


def numbers(text: str, skip_labels: bool = True) -> list[float]:
    """Numbers as values. Labels such as 'Fig. 2', 'Table S4', 'stage II' or claim ids are skipped."""
    out = []
    for m in _NUM.finditer(text or ""):
        if skip_labels and _LABEL_BEFORE.search((text or "")[max(0, m.start() - 14):m.start()]):
            continue
        out.append(_val(m))
    return out


def same(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))


def contains(pool: list[float] | set[float], x: float) -> bool:
    return any(same(x, p) for p in pool)


def claim_numbers(claim: dict) -> list[float]:
    """Distinct numbers the claim states (from its verbatim quote; its text if the quote has none)."""
    vals = numbers(claim.get("quote", "")) or numbers(claim.get("text", ""))
    out: list[float] = []
    for v in vals:
        if not contains(out, v):
            out.append(v)
    return out


def is_own_target(reported_value: str, claim: dict) -> bool:
    """True if every number of the reported value is a number the claim states."""
    rv = numbers(reported_value, skip_labels=False)
    cn = claim_numbers(claim)
    return bool(rv) and all(contains(cn, x) for x in rv)


def computed_forms(values) -> set[float]:
    """A computed result may be written rounded (0-2 decimals) or as a percentage/fraction."""
    out: set[float] = set()
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        for x in (f, f * 100, f / 100):
            for d in (0, 1, 2):
                out.add(round(x, d))
    return out


def untraced(text: str, allowed: set[float]) -> list[float]:
    """Numbers in text not in the allowed pool. Small integers (<=10, no %) and '95% CI' are tolerated."""
    bad = []
    t = _CI.sub("", text or "")
    for m in _NUM.finditer(t):
        if _LABEL_BEFORE.search(t[max(0, m.start() - 14):m.start()]):
            continue
        v = _val(m)
        pct = t[m.end():m.end() + 2].lstrip().startswith("%")
        if not pct and v <= 10 and v == int(v):
            continue
        if not contains(allowed, v):
            bad.append(v)
    return bad


_WORD = re.compile(r"[A-Za-z][A-Za-z-]{3,}")
_STOP = {"with", "that", "this", "from", "were", "than", "have", "been", "which", "their", "there", "about", "into",
         "also", "only", "more", "less", "after", "before", "between", "among", "these", "those", "such", "when", "where",
         "does", "they", "them", "what", "your", "would", "could", "should", "other", "each", "most", "some"}


def _content_words(s: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(s or "")} - _STOP


def table_windows(raw: str, above: int = 15, max_chars: int = 500) -> list[str]:
    """For each line holding a number: that line with up to `above` lines before it, verbatim except whitespace,
    cut to the last `max_chars` characters (the number's line is always kept)."""
    lines = [x.strip() for x in raw.splitlines() if x.strip()]
    out = []
    for i, line in enumerate(lines):
        if not re.search(r"\d", line):
            continue
        w = " ".join(lines[max(0, i - above): i + 1])
        if len(w) > max_chars:
            w = w[-max_chars:].split(" ", 1)[-1] if len(line) < max_chars else line
        out.append(w)
    return out


def paper_finder(ing: dict):
    """Returns find(value, context) -> {doc, page, quote} | None. A number counts as found only in a paper sentence
    that contains it AND shares a content word with the model's sentence (a bare page number or reference does not count)."""
    sentences = []
    for d in ing.get("docs", []):
        for pg in d.get("pages", []):
            text = re.sub(r"\s+", " ", pg.get("text") or "")
            segments = [s for s in re.split(r"(?<=[.;:!?])\s+", text) if len(s) >= 15]
            for s in segments:
                if len(s) <= 600:
                    # words from the de-hyphenated text ('me- dian' -> 'median'); the quote stays as printed
                    sentences.append((d["doc"], pg["page"], s, numbers(s), _content_words(re.sub(r"(\w)-\s+(\w)", r"\1\2", s))))
            if any(len(s) > 600 for s in segments):
                # tables come out of PDFs as one long run with no sentence punctuation: search each line that
                # holds a number together with the lines above it (row and column labels)
                for w in table_windows(pg.get("text") or ""):
                    sentences.append((d["doc"], pg["page"], w, numbers(w), _content_words(w)))

    def find(value: float, context: str) -> dict | None:
        ctx = _content_words(context)
        best, best_score = None, 0
        for doc, page, s, nums, words in sentences:
            if contains(nums, value):
                score = len(ctx & words)
                if score > best_score:
                    best, best_score = {"doc": doc, "page": page, "quote": s.strip()}, score
        if best is None and _pct(value).search(context or ""):
            # a percentage is distinctive enough on its own: accept the paper sentence printing the same
            # number WITH '%' even if the wording differs; its own words are shown to the reader
            for doc, page, s, nums, words in sentences:
                if _pct(value).search(s):
                    return {"doc": doc, "page": page, "quote": s.strip()}
        return best
    return find


def _pct(value: float):
    return re.compile(rf"(?<![\d.]){re.escape(f'{value:g}')}\s?%")


def scrub(text: str, allowed: set[float], finder=None) -> tuple[str, list[str], list[dict]]:
    """Keep a sentence if each number is in the allowed pool or, failing that, is found in the paper (its verbatim
    sentence is returned as an extra citation). Remove only sentences with a number found nowhere.
    Returns (clean text, removed sentences, extra citations)."""
    kept, removed, cites = [], [], []
    for s in _SENT.split(text or ""):
        bad = untraced(s, allowed)
        found = [finder(v, s) for v in bad] if (bad and finder) else []
        if bad and not (found and all(found)):
            removed.append(s)
            continue
        kept.append(s)
        for f in found:
            if f and f not in cites:
                cites.append(f)
    return " ".join(kept).strip(), removed, cites


def pool(*texts: str, computed=()) -> set[float]:
    out: set[float] = set()
    for t in texts:
        out.update(numbers(t or "", skip_labels=False))
    return out | computed_forms(computed)


# ---- thresholds: "greater than 95%", "> 95%", "P < 0.01", "at least 80%"
_OPS = [(r"(?:>=|≥|at least|no less than)", ">="), (r"(?:<=|≤|at most|no more than)", "<="),
        (r"(?:>|greater than|more than|higher than|above|over|exceed(?:s|ed|ing)?)", ">"),
        (r"(?:<|less than|fewer than|lower than|below|under)", "<")]


def threshold_op(text: str, value: float) -> str | None:
    """The comparison a text attaches to a number ('greater than 95%' -> '>'), or None."""
    for m in _NUM.finditer(text or ""):
        if not same(_val(m), value):
            continue
        before = (text or "")[max(0, m.start() - 22):m.start()].lower()
        for pat, op in _OPS:
            if re.search(pat + r"\s*(?:the\s+)?$", before):
                return op
    return None


def satisfies(op: str, computed: float, x: float) -> bool:
    return {">": computed > x, ">=": computed >= x, "<": computed < x, "<=": computed <= x}[op]


def ratio_pairs(text: str) -> list[tuple[float, float]]:
    """'3 of 250', '3/250', '3 out of 250' pairs stated in a text."""
    out = []
    for m in re.finditer(r"(?<![\w.])(\d[\d,]*)\s*(?:of|out of|/)\s*(\d[\d,]*)(?![\d.])", text or ""):
        k, n = float(m.group(1).replace(",", "")), float(m.group(2).replace(",", ""))
        if 0 < n and 0 <= k <= n:
            out.append((k, n))
    return out


def derive_threshold(claim_quote: str, x: float, reproduced: list[float]) -> str | None:
    """If the claim states a threshold on x (e.g. '>95%') and also states k of n with k and n reproduced from data,
    check k/n or 1 - k/n (as %) against it in code. Returns the derivation text if it holds, else None."""
    op = threshold_op(claim_quote, x)
    if not op:
        return None
    for k, n in ratio_pairs(claim_quote):
        if not (contains(reproduced, k) and contains(reproduced, n)):
            continue
        for label, val in ((f"{k:g}/{n:g}", 100 * k / n), (f"1 - {k:g}/{n:g}", 100 * (1 - k / n))):
            if satisfies(op, val, x):
                return f"derived in code from reproduced numbers: {label} = {val:.2f}% {op} {x:g}%"
    return None
