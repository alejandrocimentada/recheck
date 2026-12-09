"""Step 7: does the evidence justify each claim as worded? Fixed checklist, every point backed by a verbatim quote."""
from __future__ import annotations

from .ingest import paper_text
from .llm import call_json
from .quotes import locate
from .schemas import FlawConfirmation, InferenceOut

PROMPT = """You check whether a paper's evidence justifies each of its main claims AS WORDED. Use only the paper text.

For EACH claim, assess every checklist item:
- design_population: do the study design and population match the claim? (e.g. diagnosed cases vs the population the claim is about; case-control vs cohort)
- multiple_comparisons: many tests without correction?
- independent_validation: is performance/effect validated on independent data, or only on the data used to build it?
- confounding: are obvious confounders handled?
- effect_size_vs_significance: is a statistically significant effect also large enough to matter for the claim?
- sample_independence: are the units independent (e.g. relatives or repeated measures counted as separate cases)?
- overreach: is the claim's wording stronger than the evidence?
status: ok / concern / serious (would undermine the claim) / not_applicable / unclear.
Every point except not_applicable MUST have a verbatim quote copied character by character from the paper, with DOC and
PAGE from the nearest [[DOC ... | PAGE n]] marker. If you cannot quote the paper for a point, use status unclear.
Speculation is not allowed: a concern must rest on what the paper says or omits, quoted.
overall: justified (no concern beyond minor), overreach (claim stronger than evidence), serious_flaw (a serious item), unclear.

Then write 3-8 questions for the authors that follow from your concerns, the ambiguous consistency checks below and the
claims that lack data. Each question must be answerable by the authors; give the related claim id.

AMBIGUOUS OR FAILED CONSISTENCY CHECKS (computed by code):
{checks}

CLAIMS WITH NO DATA OR CODE IN THE FOLDER TO TEST THEM:
{nodata}

CLAIMS:
{claims}

PAPER TEXT:
{text}
"""


async def check_inference(S: dict, ledger) -> None:
    ing = S["ing"]
    out: InferenceOut = await call_json(
        PROMPT.format(
            claims="\n".join(f"{c['id']}: {c['text']} | conditions: {c['conditions']}" for c in S["claims"]),
            checks="\n".join(f"- {k['id']} ({k['result']}) p.{k['page']}: {k['detail']}" for k in S.get("checks", [])
                             if k["result"] != "pass")[:4000] or "(none)",
            nodata="\n".join(f"- {cid}" for cid, p in (S.get("plan") or {}).items() if not p.get("data_files")) or "(none)",
            text=paper_text(ing, role=None, max_chars=450_000),
        ),
        InferenceOut, step="7_inference", ledger=ledger, tier="main",
    )
    res = {}
    for ci in out.claims:
        points = []
        for p in ci.points:
            d = p.model_dump()
            if p.status in ("concern", "serious", "ok"):
                loc = locate(p.quote, ing, p.doc, p.page) if p.quote else None
                if not loc:
                    # No verified quote: it can only become a question, never evidence (honesty rule).
                    d["status_original"] = p.status
                    d["status"] = "unclear"
                    d["quote_verified"] = False
                else:
                    d.update(doc=loc["doc"], page=loc["page"], quote_verified=True)
            points.append(d)
        overall = ci.overall
        statuses = {p["status"] for p in points}
        # Re-derive overall from verified points only.
        if overall == "serious_flaw" and "serious" not in statuses:
            overall = "overreach" if "concern" in statuses else "unclear"
        if overall == "overreach" and not ({"concern", "serious"} & statuses):
            overall = "unclear"
        res[ci.claim_id] = {"points": points, "overall": overall}
    S["inference"] = res
    ids = {c["id"] for c in S["claims"]}
    S["questions"] = [q.model_dump() for q in out.questions if not q.claim_id or q.claim_id in ids][:8]



# Only these checklist items can make a model-flagged flaw count as serious (block Verified, trigger Major revision).
# Overreach and the other items, even when confirmed, go to Reporting gaps and Questions and lower confidence.
# Data integrity is never a model item: it comes only from code findings (data files that disagree with each other),
# see verdict.py.
MAJOR_ITEMS = ("design_population", "confounding", "independent_validation")
MAX_CONFIRM_CALLS = 2          # per paper
PAGE_MARGIN = 1                # pages sent around each cited page

CONFIRM_PROMPT = """A first reviewer flagged a SERIOUS design flaw in a paper. Check it independently and strictly.

CLAIM {cid}: {claim}
FLAGGED CHECKLIST ITEM: {item}
REVIEWER'S EXPLANATION: {explanation}
QUOTE THE REVIEWER GAVE: "{quote}"

Question: does the paper's own text show a flaw that would undermine this claim AS WORDED?
Answer "no" if it is only a limitation, if the paper addresses it (adjusts for it, validates independently, uses a
design that avoids it), if the claim's wording is already qualified accordingly, or if you are unsure.
Give the single sentence from the paper that most directly shows the flaw (yes) or addresses it (no), copied character
by character, with DOC and PAGE from the nearest [[DOC ... | PAGE n]] marker. Use only the pages below (the cited
pages and their neighbours).

PAPER PAGES:
{text}
"""


def core_ids(claims: list[dict]) -> set[str]:
    return {c["id"] for c in claims if c.get("importance") == "core"} or {c["id"] for c in claims}


def page_window(ing: dict, cited: list[tuple[str, int]], margin: int = PAGE_MARGIN) -> str:
    """Only the cited page(s) plus `margin` pages before and after, with page markers."""
    want = {(d, p + k) for d, p in cited if d and p for k in range(-margin, margin + 1)}
    out = []
    for d in ing["docs"]:
        for pg in d["pages"]:
            if (d["doc"], pg["page"]) in want:
                out.append(f"\n[[DOC {d['doc']} | PAGE {pg['page']}]]\n{pg['text']}")
    return "".join(out)


def apply_confirmation(inf: dict, results: dict) -> dict:
    """Pure rule, in code. A claim keeps overall 'serious_flaw' only if one of its serious points is a design item
    (MAJOR_ITEMS) and was confirmed (yes + a sentence that passes the quote check). Any other serious flag becomes
    'serious_flag': listed as a reporting gap, lowers confidence, never blocks Verified or triggers Major revision.
    results: {(claim_id, point_index): {'undermines', 'quote_verified', ...}}. Idempotent."""
    for cid, ci in inf.items():
        if ci["overall"] not in ("serious_flaw", "serious_flag"):
            continue
        counts = False
        for i, p in enumerate(ci["points"]):
            if p["status"] != "serious":
                continue
            r = results.get((cid, i))
            if r is None and "confirmed" in p:     # already decided by an earlier pass: keep it
                counts |= p["confirmed"] and p["item"] in MAJOR_ITEMS
                continue
            p["confirmation"] = r or {"undermines": None, "quote_verified": False,
                                      "reason": "not checked (claim is not core, per-paper cap reached, or the call failed)"}
            p["confirmed"] = bool(r and r["undermines"] == "yes" and r["quote_verified"])
            counts |= p["confirmed"] and p["item"] in MAJOR_ITEMS
        ci["overall"] = "serious_flaw" if counts else "serious_flag"
    return inf


async def confirm_flaws(S: dict, ledger) -> None:
    """Targeted yes/no confirmation of serious flags on core claims; made only when a flaw is flagged.
    Design items first, at most MAX_CONFIRM_CALLS per paper, each with only the cited pages and their neighbours."""
    import asyncio
    inf = S.get("inference") or {}
    core = core_ids(S.get("claims", []))
    claim_of = {c["id"]: c for c in S.get("claims", [])}
    order = {c["id"]: k for k, c in enumerate(S.get("claims", []))}
    todo = [(cid, i, p) for cid, ci in inf.items() if ci["overall"] == "serious_flaw" and cid in core
            for i, p in enumerate(ci["points"]) if p["status"] == "serious"]
    todo.sort(key=lambda t: (t[2]["item"] not in MAJOR_ITEMS, order.get(t[0], 99), t[1]))
    todo = todo[:MAX_CONFIRM_CALLS]
    results: dict = {}
    ing = S.get("ing")

    async def one(cid, i, p):
        c = claim_of.get(cid, {})
        text = page_window(ing, [(p.get("doc"), p.get("page")), (c.get("doc"), c.get("page"))])
        try:
            out = await call_json(CONFIRM_PROMPT.format(cid=cid, claim=c.get("text", ""), item=p["item"],
                                                        explanation=p.get("explanation", ""), quote=p.get("quote", ""),
                                                        text=text),
                                  FlawConfirmation, step="7_confirm_flaw", ledger=ledger, tier="main")
        except Exception as e:  # noqa: BLE001  a failed call leaves the flag unconfirmed (never Major)
            S.setdefault("failures", []).append({"step": "7_confirm_flaw", "error": str(e)[:300]})
            return
        loc = locate(out.sentence, ing, out.doc, out.page) if out.sentence else None
        results[(cid, i)] = {"undermines": out.undermines, "sentence": out.sentence, "reason": out.reason,
                             "quote_verified": bool(loc), "doc": loc["doc"] if loc else out.doc,
                             "page": loc["page"] if loc else out.page}
    if todo:
        await asyncio.gather(*(one(*t) for t in todo))
    apply_confirmation(inf, results)
