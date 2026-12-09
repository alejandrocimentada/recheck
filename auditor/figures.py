"""Step 8: read a figure with vision ONLY when a claim's evidence is figure-only.
Figure-only evidence gives at most Verified with Low confidence, and never Contradicted (values are approximate)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from .ingest import render_page_png
from . import config
from .llm import call_json
from .schemas import FigureOut

PROMPT = """This image is page {page} of a scientific paper. Claim: "{claim}" (figures: {figs}).
Does what the figure shows support the claim? Values read from a figure are approximate; say what you see.
Answer supports = yes / partly / no / unreadable."""


async def read_figures(S: dict, ledger) -> None:
    ing = S["ing"]
    main = ing.get("main_pdf")
    S["figures"] = {}
    if not main:
        return
    jobs = []
    for c in S["claims"]:
        p = (S.get("plan") or {}).get(c["id"]) or {}
        if p.get("figure_only") and p.get("figure_pages"):
            jobs.append((c, p))
    jobs.sort(key=lambda j: j[0].get("importance") != "core")      # core claims first
    S["figures_skipped"] = [c["id"] for c, _ in jobs[config.MAX_FIGURE_CALLS:]]
    jobs = jobs[: config.MAX_FIGURE_CALLS]

    async def one(c, p):
        page = p["figure_pages"][0]
        n_pages = next((len(d["pages"]) for d in ing["docs"] if d["doc"] == main), 0)
        if not 1 <= page <= n_pages:
            return
        img = render_page_png(Path(ing["folder"]) / main, page)
        out: FigureOut = await call_json(PROMPT.format(page=page, claim=c["text"], figs=", ".join(p["figure_refs"])),
                                         FigureOut, step="8_figures", ledger=ledger, images=[img], tier="main")
        S["figures"][c["id"]] = {"doc": main, "page": page, "figure_refs": p["figure_refs"], **out.model_dump()}

    await asyncio.gather(*(one(c, p) for c, p in jobs))
