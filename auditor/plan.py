"""Step 5: link each claim to the numbers, files and figures that could test it (model), and list
reproduction targets: reported values that the folder's data/code could recompute."""
from __future__ import annotations

import json

from .llm import call_json
from .quotes import locate
from .schemas import PlanOut

PROMPT = """You plan the audit of a scientific paper. For each main claim decide what evidence could test it.

MAIN CLAIMS:
{claims}

EXTRACTED NUMBERS (id, page, quote):
{numbers}

FILES IN THE PAPER FOLDER (path, kind, profile of tables: sheet/object name, columns, rows):
{files}

FIGURE CAPTIONS / MENTIONS (page: text):
{figures}

Tasks:
1. For every claim: number_ids that are evidence for it; data_files (folder-relative paths from the list ONLY) that could
   test it; figure_refs it relies on; figure_only = true only if no text/table numbers support it and only figures do;
   figure_pages = main-paper pages of those figures.
2. targets: reported values (in the paper text) that can be RECOMPUTED from the listed data files. Only when a file
   plausibly contains the inputs (check the columns). Give the exact reported value as printed, a verbatim quote and page,
   and a precise description (population, subset, metric). Prefer the values behind core claims. Max 12 targets.
   If no file can recompute anything, return an empty list.
Use only the information given. File paths must be copied exactly.
"""


def _files_block(ing: dict) -> str:
    lines = []
    for e in ing["inventory"]:
        if e.get("excluded") or e["kind"] in ("readme",):
            continue
        line = f"- {e['path']} [{e['kind']}, {e['size_bytes']} bytes]"
        prof = e.get("profile") or {}
        for t in prof.get("tables", [])[:30]:
            line += f"\n    table '{t['name']}': {t['n_rows']} rows; title: {t.get('title_row') or ''}; columns: {', '.join(map(str, t['columns'][:40]))}"
        if prof.get("error"):
            line += f"\n    (unreadable: {prof['error']})"
        lines.append(line)
    return "\n".join(lines) or "(no files besides the paper)"


def _figures_block(ing: dict) -> str:
    import re
    out = []
    for d in ing["docs"]:
        if d["role"] != "paper":
            continue
        for pg in d["pages"]:
            for m in re.finditer(r"((?:Fig\.|Figure|FIG\.?)\s*\d+[^\n]{0,160})", pg["text"]):
                out.append(f"p.{pg['page']}: {m.group(1).strip()}")
    return "\n".join(out[:80]) or "(none found)"


async def make_plan(S: dict, ledger) -> None:
    ing = S["ing"]
    nums = "\n".join(f"{x['id']} p.{x['page']}: {x['quote'][:140]}" for x in S["numbers"][:200]) or "(none)"
    out: PlanOut = await call_json(
        PROMPT.format(
            claims="\n".join(f"{c['id']} [{c['importance']}] (p.{c['page']}): {c['text']} | conditions: {c['conditions']}" for c in S["claims"]),
            numbers=nums, files=_files_block(ing), figures=_figures_block(ing),
        ),
        PlanOut, step="5_plan", ledger=ledger,
    )
    valid_files = {e["path"] for e in ing["inventory"] if not e.get("excluded")}
    valid_nums = {x["id"] for x in S["numbers"]}
    plans = {}
    for cp in out.claims:
        d = cp.model_dump()
        d["data_files"] = [f for f in d["data_files"] if f in valid_files]
        d["number_ids"] = [n for n in d["number_ids"] if n in valid_nums]
        plans[cp.claim_id] = d
    targets = []
    for t in out.targets:
        loc = locate(t.quote, ing, t.doc, t.page)
        files = [f for f in t.files if f in valid_files]
        if not loc or not files:
            continue
        d = t.model_dump()
        d.update(files=files, doc=loc["doc"], page=loc["page"])
        targets.append(d)
    S["plan"] = plans
    S["targets"] = targets
