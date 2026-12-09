"""Math symbols drawn by symbol fonts that have no Unicode mapping.

Some typesetting systems put the minus sign, plus-minus and less/greater-or-equal into small symbol fonts whose glyphs
sit at the codes of ordinary characters: the PDF then extracts '−0.22±0.15' as '20.2260.15'. Neither the font name
nor its glyph names ('two', 'six') say what is drawn, so we look at the shape: the glyph is rendered and classified by
its structure (a flat bar; a bar under a plus, '<' or '>'). Only fonts that draw no letters anywhere in the document
are examined, so ordinary text is never changed. Anything not recognised with certainty is left as extracted.
"""
from __future__ import annotations

import pymupdf

SYMBOLS = "−±≤≥"


def _bitmap(font: pymupdf.Font, ch: str, size: int = 60) -> tuple[list[list[bool]], int, int] | None:
    doc = pymupdf.open()
    page = doc.new_page(width=160, height=160)
    tw = pymupdf.TextWriter(page.rect)
    tw.append((40, 110), ch, font=font, fontsize=size)
    tw.write_text(page)
    pix = page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY)
    w, h, s = pix.width, pix.height, pix.samples
    grid = [[s[y * w + x] < 128 for x in range(w)] for y in range(h)]
    if not any(any(r) for r in grid):
        return None
    return grid, w, h


def _components(grid, w, h) -> list[dict]:
    seen = [[False] * w for _ in range(h)]
    comps = []
    for y in range(h):
        for x in range(w):
            if grid[y][x] and not seen[y][x]:
                stack, pts = [(x, y)], []
                seen[y][x] = True
                while stack:
                    cx, cy = stack.pop()
                    pts.append((cx, cy))
                    for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                        if 0 <= nx < w and 0 <= ny < h and grid[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True
                            stack.append((nx, ny))
                xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
                comps.append({"pts": pts, "x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys)})
    return [c for c in comps if len(c["pts"]) >= 4]          # ignore anti-aliasing specks


def _flat_bar(c: dict) -> bool:
    w, h = c["x1"] - c["x0"] + 1, c["y1"] - c["y0"] + 1
    return w >= 8 and h / w < 0.3


def classify_shape(grid, w, h) -> str | None:
    """'−', '±', '≤', '≥' when the drawing is unambiguous, else None."""
    comps = _components(grid, w, h)
    if len(comps) == 1 and _flat_bar(comps[0]):
        return "−"
    if len(comps) != 2:
        return None
    top, bottom = sorted(comps, key=lambda c: c["y0"])
    if not _flat_bar(bottom) or bottom["y0"] <= top["y1"]:
        return None
    tw = top["x1"] - top["x0"] + 1
    th = top["y1"] - top["y0"] + 1
    if tw < 0.6 * (bottom["x1"] - bottom["x0"] + 1) or th < 0.4 * tw:
        return None
    pts = set(top["pts"])
    cx = (top["x0"] + top["x1"]) // 2
    centre_col = sum(1 for y in range(top["y0"], top["y1"] + 1) if any((x, y) in pts for x in range(cx - 1, cx + 2)))
    left_rows = [y for y in range(top["y0"], top["y1"] + 1) if any((x, y) in pts for x in range(top["x0"], top["x0"] + 2))]
    right_rows = [y for y in range(top["y0"], top["y1"] + 1) if any((x, y) in pts for x in range(top["x1"] - 1, top["x1"] + 1))]
    mid = (top["y0"] + top["y1"]) / 2
    if centre_col >= 0.85 * th:
        return "±"                                     # a plus over a bar: full-height centre stroke
    def at_mid(rows):
        return rows and max(abs(y - mid) for y in rows) <= 0.25 * th
    def at_ends(rows):
        return rows and min(rows) <= top["y0"] + 0.2 * th and max(rows) >= top["y1"] - 0.2 * th
    if at_mid(left_rows) and at_ends(right_rows):
        return "≤"
    if at_mid(right_rows) and at_ends(left_rows):
        return "≥"
    return None


def symbol_map(doc: pymupdf.Document) -> dict[tuple[str, str], str]:
    """(font name, extracted character) -> the symbol actually drawn, for letter-free fonts in this document."""
    repertoire: dict[str, set[str]] = {}
    xrefs: dict[str, int] = {}
    for page in doc:
        for f in page.get_fonts():
            xrefs.setdefault(f[3].split("+", 1)[-1], f[0])
        for b in page.get_text("rawdict").get("blocks", []):
            for line in b.get("lines", []):
                for span in line["spans"]:
                    repertoire.setdefault(span["font"], set()).update(c["c"] for c in span["chars"])
    out = {}
    for font, chars in repertoire.items():
        if any(ch.isalpha() for ch in chars) or font not in xrefs:
            continue
        try:
            buf = doc.extract_font(xrefs[font])[3]
            f = pymupdf.Font(fontbuffer=buf) if buf else None
        except Exception:  # noqa: BLE001
            f = None
        if f is None:
            continue
        for ch in chars:
            if ch.isspace() or ch in SYMBOLS or ch in "-+<>":
                continue
            bm = _bitmap(f, ch)
            sym = classify_shape(*bm) if bm else None
            if sym:
                out[(font, ch)] = sym
    return out


def page_text(page: pymupdf.Page, smap: dict) -> str:
    """The page's text with mapped symbols; identical to get_text() when nothing is mapped on the page."""
    plain = page.get_text()
    if not smap:
        return plain
    d = page.get_text("dict")
    if not any((s["font"], ch) in smap for b in d.get("blocks", []) for ln in b.get("lines", []) for s in ln["spans"]
               for ch in s["text"]):
        return plain
    blocks = []
    for b in d.get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        lines = ["".join("".join(smap.get((s["font"], ch), ch) for ch in s["text"]) for s in ln["spans"])
                 for ln in b.get("lines", [])]
        blocks.append("\n".join(lines))
    return "\n".join(blocks) + "\n"
