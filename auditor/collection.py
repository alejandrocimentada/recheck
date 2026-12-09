"""Collection summary: shared data detected in code, conflicting findings (model, quoted), evidence still needed."""
from __future__ import annotations

import json
import re
from collections import defaultdict

from .llm import call_json
from .schemas import CollectionOut

ACCESSION = re.compile(
    r"\b(GSE\d{3,}|GSM\d{3,}|SRP\d{4,}|SRR\d{4,}|SRA\d{4,}|PRJNA\d{3,}|PRJEB\d{3,}|phs\d{6}(?:\.v\d+)?(?:\.p\d+)?|syn\d{5,}|"
    r"E-MTAB-\d+|E-GEOD-\d+|EGAS\d{6,}|EGAD\d{6,}|PXD\d{5,}|ENC[A-Z]{2}\d{3}[A-Z]{3}|"
    r"10\.5061/dryad\.[\w.]+|10\.5281/zenodo\.\d+|10\.7303/syn\d+|10\.6084/m9\.figshare\.\d+)", re.I)


def _norm_name(s: str) -> str:
    s = re.sub(r"\(.*?\)", "", s.lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def shared_data(states: list[dict]) -> list[dict]:
    idx: dict[tuple, set] = defaultdict(set)
    where: dict[tuple, list] = defaultdict(list)
    for S in states:
        pid = S["paper_id"]
        for d in S["ing"]["docs"]:
            for pg in d["pages"]:
                for m in ACCESSION.finditer(pg["text"]):
                    key = ("accession", m.group(1).lower())
                    idx[key].add(pid)
                    where[key].append(f"{pid}: `{d['doc']}` p.{pg['page']}")
        for ds in S.get("datasets", []):
            if ds.get("verified") and len(_norm_name(ds["name"])) >= 4:
                key = ("dataset name", _norm_name(ds["name"]))
                idx[key].add(pid)
                where[key].append(f"{pid}: `{ds.get('doc')}` p.{ds['page']}")
                if ds.get("accession"):
                    k2 = ("accession", ds["accession"].lower().strip())
                    idx[k2].add(pid)
                    where[k2].append(f"{pid}: `{ds.get('doc')}` p.{ds['page']}")
        for e in S["ing"]["inventory"]:
            if e["kind"] in ("data", "code"):
                key = ("identical file (SHA-256)", e["sha256"][:16])
                idx[key].add(pid)
                where[key].append(f"{pid}: `{e['path']}`")
    out = []
    for key, pids in idx.items():
        if len(pids) > 1:
            out.append({"match_type": key[0], "value": key[1], "papers": sorted(pids), "where": sorted(set(where[key]))[:10]})
    return out


PROMPT = """Below are the audited main claims of several papers (with verdicts). Find CONFLICTING findings across papers:
claims about the same quantity, population or mechanism that disagree. Only report real conflicts; an empty list is fine.
Also list what further evidence would be most needed for the collection (short items, based on the verdicts).

{claims}
"""


async def summarize(states: list[dict], ledger) -> dict:
    shared = shared_data(states)
    conflicts, further = [], []
    block = []
    for S in states:
        vmap = {v["claim_id"]: v for v in S.get("verdicts", [])}
        for c in S.get("claims", []):
            v = vmap.get(c["id"], {})
            block.append(f"[{S['paper_id']} {c['id']}] ({v.get('label', '?')}) {c['text']}")
    error = None
    if len(states) > 1 and block:
        try:
            out: CollectionOut = await call_json(PROMPT.format(claims="\n".join(block)), CollectionOut,
                                                 step="collection", ledger=ledger, tier="cheap")
            known = {(S["paper_id"], c["id"]) for S in states for c in S.get("claims", [])}
            conflicts = [c.model_dump() for c in out.conflicts if (c.paper_a, c.claim_a) in known and (c.paper_b, c.claim_b) in known]
            further = out.further_evidence
        except Exception as e:  # noqa: BLE001
            error = str(e)[:300]
    papers = []
    for S in states:
        rec = S.get("recommendation") or {}
        cnt = defaultdict(int)
        for v in S.get("verdicts", []):
            cnt[v["label"]] += 1
        papers.append({"paper_id": S["paper_id"], "title": S.get("title"), "recommendation": rec.get("recommendation"),
                       "confidence": rec.get("confidence"), "verdict_counts": dict(cnt)})
    return {"papers": papers, "shared_data": shared, "conflicts": conflicts, "further_evidence": further, "error": error}


def render_md(c: dict, states: list[dict]) -> str:
    claims = {(S["paper_id"], x["id"]): x for S in states for x in S.get("claims", [])}
    L = ["# Collection summary", "", "| Paper | Recommendation | Confidence | Verdicts |", "|---|---|---|---|"]
    for p in c["papers"]:
        L.append(f"| {p['paper_id']} | {p['recommendation']} | {p['confidence']} | " + ", ".join(f"{k}: {v}" for k, v in p["verdict_counts"].items()) + " |")
    L += ["", "## Studies that share the same data (detected in code)", ""]
    L += [f"- **{s['match_type']}** `{s['value']}`: {', '.join(s['papers'])} ({'; '.join(s['where'])})" for s in c["shared_data"]] or ["- none detected"]
    L += ["", "## Conflicting findings across papers", ""]
    for x in c["conflicts"]:
        a, b = claims.get((x["paper_a"], x["claim_a"])), claims.get((x["paper_b"], x["claim_b"]))
        L.append(f"- {x['description']}")
        if a:
            L.append(f"  - {x['paper_a']} {x['claim_a']}: `{a['doc']}` p.{a['page']} \"{a['quote'][:200]}\"")
        if b:
            L.append(f"  - {x['paper_b']} {x['claim_b']}: `{b['doc']}` p.{b['page']} \"{b['quote'][:200]}\"")
    if not c["conflicts"]:
        L.append("- none found")
    L += ["", "## Further evidence needed", ""]
    L += [f"- {x}" for x in c["further_evidence"]] or ["- see Missing information in each dossier"]
    if c.get("error"):
        L += ["", f"_Collection model step failed: {c['error']}_"]
    return "\n".join(L) + "\n"
