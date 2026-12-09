"""Steps 1-2: extract main claims (model) and gate every quote (code)."""
from __future__ import annotations

import re

from . import config
from .ingest import key_pages
from .llm import call_json
from .quotes import locate, norm
from .schemas import ClaimsOut

PROMPT = """You are auditing a scientific paper. Read it and list its MAIN claims.

Rules:
- Take the main claims from the Abstract and the Conclusions/Discussion (the paper's key findings), {lo}-{hi} claims.
- Claims must be ATOMIC: one claim = one finding that gets exactly one verdict (Verified / Contradicted / Cannot be assessed).
  * A measured result and a generalization drawn from it are SEPARATE claims
    (e.g. "X was 41% in this cohort" and "so X can guide treatment decisions" are two claims).
  * Split a sentence when its parts could get different verdicts.
  * Do NOT split one result reported over several settings or subgroups.
  * Conclusions about APPLICATION or IMPLICATION are ALWAYS separate claims, even when they share a sentence with a
    result: clinical or practical use, screening or early detection, diagnosis or prognosis, treatment or policy
    decisions, causation drawn from an association, and generalization to other populations, settings, stages or
    species. If the Abstract, title or Conclusions state such a conclusion, list it as its own claim, quoted verbatim.
- For each claim copy an exact verbatim quote from the paper (character by character, no paraphrase, no added words),
  and give the DOC and PAGE from the nearest [[DOC ... | PAGE n]] marker before the quote.
- conditions: the dataset/population/metric/setting the claim is about.
- needs: what evidence would be needed to check it (paper = text/tables in the paper, data, code, figure).
- importance: core for the headline findings, secondary otherwise.
- application_claims (required): go through the Abstract and the Conclusions sentence by sentence and list EVERY
  application or implication conclusion they state (the kinds listed above), one item each, quoted verbatim, even if
  you also listed it in claims. Return an empty list only if there is none.
- summary: what the paper claims, 150 words or fewer, neutral, no evaluation.
- datasets: every named cohort, study, database or dataset the paper uses, with accession/DOI if printed, and a verbatim quote.
Use only the paper text below (selected pages of the paper). Do not use outside knowledge about this paper.

PAPER TEXT:
{text}
"""


async def extract_claims(S: dict, ledger) -> None:
    ing = S["ing"]
    text, used, how = key_pages(ing)
    if not text.strip():
        raise RuntimeError("main paper has no readable text")
    S["claim_pages"] = {"pages": used, "chosen_by": how}
    out: ClaimsOut = await call_json(
        PROMPT.format(lo=config.MIN_CLAIMS, hi=config.MAX_CLAIMS, text=text), ClaimsOut, step="1_claims", ledger=ledger
    )
    S["title"] = out.title
    S["summary_draft"] = out.summary
    claims, dropped = [], []
    for c in out.claims:
        loc = locate(c.quote, ing, c.doc, c.page)
        if not loc:
            dropped.append({"text": c.text, "quote": c.quote, "reason": "quote not found verbatim in the paper"})
            continue
        d = c.model_dump()
        d.update(doc=loc["doc"], page=loc["page"], page_corrected=loc["moved"])
        claims.append(d)
    # Re-ask once for the dropped ones, with the failure reason (step 2 of the pipeline).
    if dropped and len(claims) < 3:   # extra call only when too few claims survived the quote gate
        retry_prompt = PROMPT.format(lo=1, hi=len(dropped), text=text) + (
            "\n\nThese claims had quotes that do NOT appear verbatim in the text. Re-extract them with exact quotes:\n"
            + "\n".join(f"- {x['text']}" for x in dropped)
        )
        out2: ClaimsOut = await call_json(retry_prompt, ClaimsOut, step="2_quote_retry", ledger=ledger, tier="main")
        still = []
        for c in out2.claims:
            loc = locate(c.quote, ing, c.doc, c.page)
            if loc:
                d = c.model_dump()
                d.update(doc=loc["doc"], page=loc["page"], page_corrected=loc["moved"])
                claims.append(d)
            else:
                still.append({"text": c.text, "quote": c.quote, "reason": "quote not found verbatim after retry"})
        dropped = still
    claims, S["application_claims"], S["claims_over_limit"] = merge_application_claims(claims, out.application_claims, ing)
    for i, c in enumerate(claims, 1):
        c["id"] = f"C{i}"
    S["claims"] = claims
    S["claims_dropped"] = dropped
    datasets = []
    for ds in out.datasets:
        loc = locate(ds.quote, ing, None, ds.page) if ds.quote else None
        datasets.append({**ds.model_dump(), "verified": bool(loc), "page": loc["page"] if loc else ds.page,
                         "doc": loc["doc"] if loc else None})
    S["datasets"] = datasets


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) > 3}


def same_claim(a: dict, b: dict) -> bool:
    """Same finding: same normalized text, or most content words shared."""
    wa, wb = _words(a["text"]), _words(b["text"])
    return norm(a["text"]) == norm(b["text"]) or (bool(wa | wb) and len(wa & wb) / len(wa | wb) >= 0.6)


def _ranked(items: list[dict]) -> list[dict]:
    """Core before secondary; the model's order kept within each group."""
    return [c for c in items if c.get("importance") == "core"] + [c for c in items if c.get("importance") != "core"]


def merge_application_claims(claims: list[dict], apps, ing) -> tuple[list[dict], list[dict], list[dict]]:
    """Two separate caps. Findings: MAX_CLAIMS, core before secondary. Application/implication claims:
    MAX_APPLICATION_CLAIMS, core first, added on top, so an application claim never displaces a finding.
    Returns (claims, application record, claims dropped at a cap)."""
    record = []
    for a in apps:
        loc = locate(a.quote, ing, a.doc, a.page)
        d = {**a.model_dump(), "kind": "application"}
        if not loc:
            record.append({**d, "status": "dropped: quote not found verbatim"})
            continue
        d.update(doc=loc["doc"], page=loc["page"], page_corrected=loc["moved"])
        dup = next((c for c in claims if same_claim(c, d)), None)
        if dup:
            dup["kind"] = "application"
            record.append({**d, "status": "already listed", "_claim": dup})
        else:
            claims.append(d)
            record.append({**d, "status": "added", "_claim": d})
    findings = [c for c in claims if c.get("kind") != "application"]
    applications = [c for c in claims if c.get("kind") == "application"]
    keep = {id(c) for c in _ranked(findings)[:config.MAX_CLAIMS]}
    keep |= {id(c) for c in _ranked(applications)[:config.MAX_APPLICATION_CLAIMS]}
    over = [{"text": c["text"], "quote": c["quote"], "kind": c.get("kind", "finding"),
             "importance": c.get("importance"), "reason": "dropped: claim limit"} for c in claims if id(c) not in keep]
    for r in record:
        c = r.pop("_claim", None)
        if c is not None and id(c) not in keep:
            r["status"] = "dropped: claim limit"
    return [c for c in claims if id(c) in keep], record, over
