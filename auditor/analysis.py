"""Steps 3+5 merged into ONE cheap-model call: numbers the regex missed, and the claim-to-evidence plan.
Regex extraction (code, free) runs first; the model adds numbers in non-standard formats or tables and links
each claim to its numbers, files and figures, and lists reproduction targets. Quote gate applies to everything."""
from __future__ import annotations

import re

from .ingest import paper_text
from .llm import call_json
from .numbers import regex_numbers
from .plan import _figures_block, _files_block
from .quotes import locate
from .schemas import AnalysisOut

PROMPT = """You plan the audit of a scientific paper. Use only the information below.

MAIN CLAIMS:
{claims}

NUMBERS ALREADY EXTRACTED BY CODE (id, page, quote):
{numbers}

FILES IN THE PAPER FOLDER (path, kind, tables: name, rows, columns):
{files}

FIGURE CAPTIONS / MENTIONS (page: text):
{figures}

Tasks:
1. numbers: reported statistics that are EVIDENCE for the main claims and are NOT in the list above (non-standard
   formats or inside tables): test statistics with df and P; estimates with 95% CI; count/total with a percentage;
   means with SD and n; sample sizes. Max 30. Give each a new id M1, M2, ... and a short verbatim quote (exact span
   containing the numbers) with its DOC and PAGE marker. Leave unknown fields empty. Do not compute anything.
2. claims: for every claim id: number_ids (from either list) that are evidence for it; data_files (paths copied
   exactly from the file list) that could test it; figure_refs it relies on; figure_only = true only if no text/table
   number supports it and only figures do; figure_pages = main-paper pages of those figures.
   comparative_statements: every verbatim span of the claim's quote that states a direction, difference or ranking
   between groups ("males were larger than females", "A was most X, followed by B and C"); may be empty.
   inferential_statements: every verbatim span of the claim's quote that needs a statistical test or model to hold
   (significance, separation, association, correlation, interaction, an effect, "no evidence", "no difference");
   may be empty. A span can be in both lists.
3. targets: reported values that can be RECOMPUTED from the listed data files, only when a file plausibly contains the
   inputs (check the columns). COVER EVERY NUMBER IN A CLAIM'S QUOTE that the data can test: a claim is only verified
   when all its numbers are recomputed. A range over a set ("ranged from 40 to 75% across six sites") needs one
   target per end, computed as the min and the max over exactly that set. Give targets for core claims first.
   ONE number per target: a range ("40 to 75%") or a list becomes separate targets, one per number. State the paper's
   denominator in the description when the paper gives it ("of the 350 samples"), and any grouping or exclusion the paper
   applies. Give the exact reported value as printed, a verbatim quote and page, and a precise
   description (population, subset, metric). If the paper does not state how the metric is computed, say so in the
   description. Max 16. Empty list if none.
4. comparisons: for each comparative statement the data files can test, one comparison: the groups in the order the
   claim states them (first = largest value of the quantity), the quantity defined so that a larger value means more
   of what the claim says (use a magnitude or flip a sign when needed and say so), whether the paper states how the
   quantity is computed, one value of it exactly as the paper prints it (for its precision; empty if none), the
   largest uncertainty the paper reports for these values (empty if none), a verbatim quote and page. Only
   descriptive comparisons of group values; a statement that needs a test (significance, separation, association)
   is not a comparison. Each group must be a set of rows the script can select directly (e.g. "site A, 2019"); when
   the claim states a direction within each of several subsets ("in each region, men earned more than women"),
   give one comparison per subset. A ranking of groups on a derived index (a ratio, a dimorphism or diversity index)
   is one comparison whose quantity is that index per group. Cover every comparative statement the data can test.
   Max 12. Empty list if none.

PAPER TEXT:
{text}
"""


async def analyse(S: dict, ledger) -> None:
    ing = S["ing"]
    nums = regex_numbers(ing)
    for i, x in enumerate(nums, 1):
        x["id"] = f"N{i}"
    out: AnalysisOut = await call_json(
        PROMPT.format(
            claims="\n".join(f"{c['id']} [{c['importance']}] (p.{c['page']}): {c['text']} | conditions: {c['conditions']}"
                             f" | quote: \"{c.get('quote', '')}\""
                             for c in S["claims"]),
            numbers="\n".join(f"{x['id']} p.{x['page']}: {x['quote'][:140]}" for x in nums[:150]) or "(none)",
            files=_files_block(ing), figures=_figures_block(ing),
            text=paper_text(ing, role="paper", max_chars=300_000),
        ),
        AnalysisOut, step="3_5_analysis", ledger=ledger, tier="main",   # decides what gets recomputed: main model
    )
    # model numbers: quote gate, then keep their M ids
    rejected = 0
    for n in out.numbers:
        loc = locate(n.quote, ing, n.doc, n.page)
        if not loc or not re.match(r"^M\d+$", n.id or ""):
            rejected += 1
            continue
        d = n.model_dump()
        d.update(doc=loc["doc"], page=loc["page"], source="model")
        nums.append(d)
    S["numbers"] = nums
    S["numbers_rejected_quotes"] = rejected

    valid_files = {e["path"] for e in ing["inventory"] if not e.get("excluded")}
    valid_nums = {x["id"] for x in nums}
    claim_ids = {c["id"] for c in S["claims"]}
    S["plan"] = {}
    for cp in out.claims:
        if cp.claim_id not in claim_ids:
            continue
        d = cp.model_dump()
        d["data_files"] = [f for f in d["data_files"] if f in valid_files]
        d["number_ids"] = [n for n in d["number_ids"] if n in valid_nums]
        S["plan"][cp.claim_id] = d
    targets = []
    for t in out.targets:
        loc = locate(t.quote, ing, t.doc, t.page)
        files = [f for f in t.files if f in valid_files]
        if not loc or not files or t.claim_id not in claim_ids:
            continue
        d = t.model_dump()
        d.update(files=files, doc=loc["doc"], page=loc["page"])
        targets.append(d)
    S["targets"] = targets
    comps = []
    for c in out.comparisons:
        loc = locate(c.quote, ing, c.doc, c.page)
        files = [f for f in c.files if f in valid_files]
        if not loc or not files or c.claim_id not in claim_ids or len(c.groups) < 2:
            continue
        d = c.model_dump()
        d.update(files=files, doc=loc["doc"], page=loc["page"])
        comps.append(d)
    S["comparisons"] = comps
    await _fill_gaps(S, ledger, valid_files, claim_ids)


GAP_PROMPT = """Some numbers in a paper's CORE claims have no recompute target yet. For each one below, if the data files
can test it, give a target (same rules as before: one number per target, the exact reported value as printed,
a verbatim quote with DOC and PAGE, the paper's denominator, subset and grouping in the description). For threshold
wording ("greater than 95%", "P < 0.01") the target is the underlying quantity (e.g. the specificity itself) and the
reported value is printed with its sign (">95%"). Leave out numbers the files cannot test. Use target ids G1, G2, ...

MISSING NUMBERS (claim id, number, claim quote):
{gaps}

FILES IN THE PAPER FOLDER (path, kind, tables: name, rows, columns):
{files}
"""


async def _fill_gaps(S: dict, ledger, valid_files: set, claim_ids: set) -> None:
    """Send the claim-to-evidence step back ONCE for core claims whose numbers have no target (only when needed)."""
    from .numguard import claim_numbers, contains, numbers
    gaps = []
    for c in S["claims"]:
        if c.get("importance") != "core" or not (S.get("plan", {}).get(c["id"], {}).get("data_files")):
            continue
        covered = [x for t in S["targets"] if t["claim_id"] == c["id"] for x in numbers(t["reported_value"], skip_labels=False)]
        for x in claim_numbers(c):
            if not contains(covered, x):
                gaps.append(f"- {c['id']}: {x:g} | \"{c['quote']}\"")
    S["target_gaps"] = gaps
    if not gaps:
        return
    out: AnalysisOut = await call_json(GAP_PROMPT.format(gaps="\n".join(gaps), files=_files_block(S["ing"])),
                                       AnalysisOut, step="3_5_gap_targets", ledger=ledger, tier="main")
    have = {t["target_id"] for t in S["targets"]}
    for t in out.targets:
        loc = locate(t.quote, S["ing"], t.doc, t.page)
        files = [f for f in t.files if f in valid_files]
        if not loc or not files or t.claim_id not in claim_ids or t.target_id in have:
            continue
        d = t.model_dump()
        d.update(files=files, doc=loc["doc"], page=loc["page"])
        S["targets"].append(d)
