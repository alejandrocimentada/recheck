"""Quote gate: a quote counts only if it appears verbatim (after normalisation) on the cited page.

Normalisation only removes PDF artefacts (ligatures, Unicode minus/dashes/quotes, line-break hyphenation,
whitespace, case). It never makes a fuzzy match.
"""
from __future__ import annotations

import re
import unicodedata

_MAP = {
    "−": "-", "–": "-", "—": "-", "‐": "-", "‑": "-", "­": "",
    "‘": "'", "’": "'", "“": '"', "”": '"', "′": "'", "´": "'",
    "×": "x", "·": ".", " ": " ", " ": " ", " ": " ",
    "ﬁ": "fi", "ﬂ": "fl", "ﬀ": "ff", "ﬃ": "ffi", "ﬄ": "ffl",
}
_TRANS = str.maketrans(_MAP)
MIN_QUOTE_CHARS = 12


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = s.translate(_TRANS)
    s = re.sub(r"-\s*\n\s*", "", s)          # hyphenation at line break: "detec-\ntion" -> "detection"
    s = re.sub(r"\s+", "", s)                 # whitespace differs a lot in PDFs: drop it entirely
    return s.lower()


def _segments(quote: str) -> list[str]:
    parts = re.split(r"\.\.\.|…|\[\.\.\.\]", quote)
    return [norm(p) for p in parts if len(norm(p)) >= 4]


def quote_on_text(quote: str, text: str) -> bool:
    segs = _segments(quote)
    if not segs or sum(len(s) for s in segs) < MIN_QUOTE_CHARS:
        return False
    hay = norm(text)
    pos = 0
    for s in segs:
        i = hay.find(s, pos)
        if i < 0:
            return False
        pos = i + len(s)
    return True


def locate(quote: str, ing: dict, doc: str | None = None, page: int | None = None) -> dict | None:
    """Verify a quote. Try the cited page first, then neighbours, then anywhere.
    Returns {'doc','page','moved'} or None. A moved quote keeps the verified location, not the claimed one."""
    docs = ing["docs"]
    order = []
    if doc and page:
        order += [(doc, page), (doc, page - 1), (doc, page + 1)]
    for d in docs:
        for pg in d["pages"]:
            order.append((d["doc"], pg["page"]))
    seen = set()
    for dname, pno in order:
        if (dname, pno) in seen:
            continue
        seen.add((dname, pno))
        d = next((x for x in docs if x["doc"] == dname), None)
        if not d:
            continue
        pg = next((x for x in d["pages"] if x["page"] == pno), None)
        if pg and quote_on_text(quote, pg["text"]):
            return {"doc": dname, "page": pno, "moved": (dname, pno) != (doc, page)}
    return None
