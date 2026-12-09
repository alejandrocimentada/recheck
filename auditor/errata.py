"""Step 1b: corrections/errata in the paper folder (rule 5a). One model call per paper that has any; the call lists
what each correction changes and which main claims it touches. Code keeps a change only if its quote is found
verbatim in the correction and its claim IDs exist. Verdicts are not changed: a corrected value is flagged on the
claim (evidence citation) and listed as a documented problem, quoting the correction with its page."""
from __future__ import annotations

from pydantic import BaseModel, Field

from .llm import call_json
from .quotes import locate


class ErratumChange(BaseModel):
    claim_ids: list[str] = Field(description="IDs of the main claims whose statement, numbers or evidence this change "
                                             "affects; empty list if it affects none of them")
    location_in_paper: str = Field(description="Where the paper is changed, as the correction states it "
                                               "(e.g. 'Table 2', 'Fig. 1A', 'Results, second paragraph')")
    original: str = Field(description="What the paper originally said, as the correction states it; empty if not stated")
    corrected: str = Field(description="What it should say according to the correction")
    quote: str = Field(description="Exact verbatim sentence(s) from the CORRECTION stating this change, copied character by character")
    doc: str = Field(description="Correction document name from the [[DOC ...]] marker")
    page: int = Field(description="Page number from the [[PAGE n]] marker where the quote appears")


class ErrataOut(BaseModel):
    changes: list[ErratumChange]


PROMPT = """The paper's authors or publisher issued the correction(s) below. List EVERY change they make to the paper.
For each change: where in the paper, what it originally said, what it should say, an exact verbatim quote from the
correction, and which of the MAIN CLAIMS below it affects (a claim is affected if the change alters a number, statement,
table, figure or data the claim relies on). Use only the texts below.

MAIN CLAIMS:
{claims}

CORRECTION TEXT:
{text}
"""


async def read_errata(S: dict, ledger) -> None:
    corr = S["ing"].get("corrections") or []
    S["errata"] = {"docs": [d["doc"] for d in corr], "changes": [], "dropped": []}
    if not corr or not S.get("claims"):
        return
    text = "".join(f"\n[[DOC {d['doc']} | PAGE {pg['page']}]]\n{pg['text']}" for d in corr for pg in d["pages"])
    if not text.strip():
        S["errata"]["dropped"].append({"reason": "correction has no readable text"})
        return
    claims = "\n".join(f"{c['id']}: {c['text']} (quote: \"{c['quote'][:300]}\")" for c in S["claims"])
    out: ErrataOut = await call_json(PROMPT.format(claims=claims, text=text[:60_000]), ErrataOut,
                                     step="1b_errata", ledger=ledger, tier="cheap")
    valid = {c["id"] for c in S["claims"]}
    for ch in out.changes:
        loc = locate(ch.quote, {"docs": corr}, ch.doc, ch.page)
        d = ch.model_dump()
        if not loc:
            S["errata"]["dropped"].append({**d, "reason": "quote not found verbatim in the correction"})
            continue
        bad = [c for c in d["claim_ids"] if c not in valid]
        d["claim_ids"] = [c for c in d["claim_ids"] if c in valid]
        d.update(doc=loc["doc"], page=loc["page"], unknown_claim_ids=bad)
        S["errata"]["changes"].append(d)


def errata_problems(S: dict) -> list[dict]:
    """Documented problems for verified corrections (each quoting the correction with doc and page)."""
    out = []
    for ch in (S.get("errata") or {}).get("changes", []):
        was = f" from \"{ch['original']}\"" if ch["original"] else ""
        who = f"[{', '.join(ch['claim_ids'])}] " if ch["claim_ids"] else ""
        out.append({"type": "erratum", "severity": "corrected by the authors/publisher", "claims": ch["claim_ids"],
                    "ref": ", ".join(ch["claim_ids"]) or ch["doc"],
                    "text": f"{who}The correction changes {ch['location_in_paper']}{was} to \"{ch['corrected']}\".",
                    "quote": ch["quote"], "doc": ch["doc"], "page": ch["page"]})
    return out
