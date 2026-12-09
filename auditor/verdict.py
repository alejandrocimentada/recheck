"""Step 9: verdict per claim from a fixed decision table, plus recommendation and confidence from fixed rules.
Code decides; the model only supplied evidence records.

Labels (organizers, 7 Dec): Verified / Contradicted / Cannot be assessed. No partial label.
- Contradicted: strict rule. A consistency check fails under every reasonable reading, or an aligned recomputation
  from the folder's data does not match the reported value.
- Verified: the claim's OWN numbers (those in its quote) are ALL recomputed and every one matches (from raw data or
  tables), and no serious design flaw undermines it. A claim whose quote states no number but directions or rankings
  ('A larger than B') is Verified only if EVERY such statement was tested and holds by more than the paper's precision
  and reported uncertainty, and the quote states nothing that needs a statistical test. Partial coverage is never Verified. Targets that are not the
  claim's own numbers (e.g. cohort description) are context and never decide its verdict.
  Or the claim is supported by a figure only: then confidence is Low.
- Cannot be assessed: everything else, with a note of what WAS checked.
Overreach is never a label: it becomes a reporting gap and a question, and lowers confidence and the recommendation.
A serious design flaw counts (blocks Verified, triggers Major revision) only if it is a design item (population,
confounding, independent validation), is on a core claim and passes a targeted yes/no confirmation call
whose supporting sentence passes the quote check. Any other serious flag (unconfirmed, or overreach and other items even
when confirmed) is 'serious_flag': a reporting gap and a question that lowers confidence.
Data integrity is a serious flaw only when code finds it (the folder's data files disagree with each other on a core
claim's numbers): that claim is Cannot be assessed and the paper gets Major revision. The model never raises it.
A claim's statement that needs a statistical test (significance, association, 'no difference') blocks Verified unless a
test result stated in it was itself reproduced; reproduced numbers alone are not enough.
"""
from __future__ import annotations

import re
from collections import Counter

from .config import CANNOT, CONTRADICTED, LABELS, TIERS, VERIFIED
from .direction import HOLDS, REVERSED, overlaps
from .inference import MAJOR_ITEMS
from .numguard import claim_numbers, contains, derive_threshold, is_own_target, numbers
from .quotes import norm

SEV_RANK = {"concern": 0, "concern (serious flag not confirmed)": 1, "concern (confirmed)": 2, "serious": 3}
CONF_BY_TIER = {1: "High", 2: "High", 3: "Medium", 4: "Low"}
LOWER = {"High": "Medium", "Medium": "Low", "Low": "Low"}


def _test_reproduced(stmt: str, ok_runs: list[dict]) -> bool:
    """A statement needing a statistical test counts as reproduced only if a matched, aligned recomputation reproduces a
    number the statement itself states (e.g. its p-value or test statistic). Statements without numbers never are."""
    stated = numbers(stmt)
    return any(r.get("aligned") and any(contains(stated, x) for x in numbers(str(r["reported"]))) for r in ok_runs) if stated else False


def _checked_note(ok_checks, amb_checks, cov, fig) -> str:
    parts = []
    if cov["claim_numbers"]:
        parts.append(f"{len(cov['matched'])} of {len(cov['claim_numbers'])} numbers in the claim reproduced from the folder's data"
                     + (f" (not reproduced: {', '.join(f'{x:g}' for x in cov['missing'])})" if cov["missing"] and cov["matched"] else ""))
    if cov.get("derived"):
        parts += cov["derived"]
    if cov["unconfirmed"]:
        parts.append(f"{len(cov['unconfirmed'])} recomputation(s) matched but could not be confirmed as the paper's exact definition")
    if ok_checks or amb_checks:
        parts.append(f"{len(ok_checks)} internal consistency check(s) passed" + (f", {len(amb_checks)} ambiguous" if amb_checks else ""))
    if fig:
        parts.append(f"figure read visually: supports={fig.get('supports')}")
    return "; ".join(parts) or "nothing in the folder could be checked against this claim"


def claim_verdict(claim: dict, S: dict) -> dict:
    cid = claim["id"]
    plan = (S.get("plan") or {}).get(cid, {})
    nids = set(plan.get("number_ids", []))
    checks = [k for k in S.get("checks", []) if k["number_id"] in nids or nids & set(k.get("related_number_ids", []))]
    all_runs = [r for r in S.get("runs", []) if r["claim_id"] == cid]
    own_runs = [r for r in all_runs if is_own_target(r["reported"], claim)]     # context targets never decide
    runs = [r for r in own_runs if r["pointer_verified"] and r["aligned"]]      # only aligned runs are evidence
    inf = (S.get("inference") or {}).get(cid, {"overall": "unclear", "points": []})
    fig = (S.get("figures") or {}).get(cid)
    overall = inf["overall"]

    contra_runs = [r for r in runs if r["match"] is False]
    contra_checks = [k for k in checks if k["result"] == "inconsistent"]
    ok_checks = [k for k in checks if k["result"] == "pass"]
    amb_checks = [k for k in checks if k["result"] == "ambiguous"]
    ok_runs = [r for r in runs if r["match"] is True]
    cov = coverage(claim, own_runs)
    note = _checked_note(ok_checks, amb_checks, cov, fig)
    reasons = []

    # directions and rankings (decided in code, auditor/direction.py)
    comp_runs = [x for x in S.get("comparison_runs", []) if x["claim_id"] == cid]
    usable = [x for x in comp_runs if x["aligned"] and x["pointer_verified"]]
    comp_ok = [x for x in usable if x["status"] == HOLDS]
    comp_contra = [x for x in usable if x["status"] == REVERSED and x.get("confirmed_by")]
    comp_block = [x for x in comp_runs if x not in comp_ok]
    stmts = plan.get("comparative_statements") or []
    inferential = plan.get("inferential_statements") or []
    uncovered = [s for s in stmts if not any(overlaps(s, x["quote"]) for x in comp_ok)]
    inferential = [s for s in inferential if not _test_reproduced(s, ok_runs)]
    order_verified = bool(not cov["claim_numbers"] and comp_ok and not comp_block and stmts and not uncovered
                          and not inferential)
    context_runs = [r for r in all_runs if r not in own_runs]
    extra = []
    if comp_runs:
        extra.append(f"{len(comp_ok)} of {len(comp_runs)} direction/ranking comparison(s) hold in the data")
    if context_runs:
        extra.append(f"{len(context_runs)} related value(s) recomputed that the claim's wording does not state")
    if extra:
        note = "; ".join(([] if note.startswith("nothing in the folder") else [note]) + extra)

    inconsistent = [r for r in own_runs if r.get("files_inconsistent")]
    if inconsistent:
        v, tier, conf = CANNOT, 3, "Low"
        reasons.append("the folder's data files disagree with each other on this claim's numbers: " + "; ".join(
            r["files_inconsistent"]["text"] for r in inconsistent))
    elif contra_runs or contra_checks or comp_contra:
        v = CONTRADICTED
        tier = min([r["tier"] for r in contra_runs + comp_contra] + [3 for _ in contra_checks])
        conf = CONF_BY_TIER[tier]
        reasons.append("reported numbers or stated order do not hold: " + "; ".join(
            [f"{r['target_id']}: {r['detail']}" for r in contra_runs] + [f"{k['id']}: {k['detail']}" for k in contra_checks]
            + [f"{x['comparison_id']}: {x['detail']} (confirmed by an independent recomputation)" for x in comp_contra]))
    elif (ok_runs and not cov["missing"] and not _blocking(own_runs, ok_runs, cov) and not comp_block
          and overall != "serious_flaw" and not inferential):
        v = VERIFIED
        tier = min(r["tier"] for r in ok_runs + comp_ok)
        conf = CONF_BY_TIER[tier]
        reasons.append("every number in the claim was recomputed from the folder's data and matches the paper"
                       + ("; every stated direction or ranking holds" if comp_ok else ""))
    elif order_verified and overall != "serious_flaw":
        v = VERIFIED
        tier = min(x["tier"] for x in comp_ok)
        conf = CONF_BY_TIER[tier]
        reasons.append("every direction or ranking the claim states holds in the folder's data by more than the "
                       "paper's reporting precision and reported uncertainty: "
                       + "; ".join(f"{x['comparison_id']}: {x['detail']}" for x in comp_ok))
    elif fig and fig.get("supports") == "yes" and not own_runs and overall != "serious_flaw":
        v, tier, conf = VERIFIED, 4, "Low"
        reasons.append("supported by a figure read visually (approximate values): Low confidence")
    else:
        v = CANNOT
        tier = 2 if ok_runs or comp_ok else 3 if ok_checks else 4
        conf = "Low"
        for x in comp_block:
            why = x["detail"] if x["aligned"] or not x.get("alignment_issues") else x["alignment_issues"][-1]
            reasons.append(f"{x['comparison_id']} ({' > '.join(x['groups'])}): {why}")
        if comp_ok and not comp_block and not cov["claim_numbers"]:
            if uncovered:
                reasons.append("not every direction or ranking in the claim was tested: "
                               + "; ".join(f"'{s[:100]}'" for s in uncovered))
            if inferential:
                reasons.append("the stated order holds, but the claim also states something that needs a statistical "
                               "test, which was not reproduced: " + "; ".join(f"'{s[:100]}'" for s in inferential))
        numbers_ok = ok_runs and not cov["missing"] and not _blocking(own_runs, ok_runs, cov) and not comp_block
        if numbers_ok and inferential and overall != "serious_flaw":
            reasons.append("values reproduced (" + ", ".join(dict.fromkeys(str(r["reported"]) for r in ok_runs))
                           + "); association test not reproduced: " + "; ".join(f"'{s[:100]}'" for s in inferential))
        elif ok_runs and overall == "serious_flaw":
            reasons.append("the numbers reproduce, but a serious design flaw (quoted) undermines the conclusion")
        elif ok_runs:
            reasons.append("only part of the claim's numbers could be reproduced; partial coverage is not verification")
        elif own_runs:
            issues = list(dict.fromkeys(i for r in own_runs for i in (r.get("alignment_issues") or [])[:1]))
            reasons.append("values were recomputed from the folder's data but none is comparable with the paper's"
                           + (": " + "; ".join(issues[:2]) if issues else ""))
        elif comp_runs:
            pass                                   # the comparison reasons above say what was tested and why it stops
        elif context_runs:
            reasons.append("values related to this claim were recomputed ("
                           + ", ".join(f"{r['target_id']} {'match' if r['match'] and r['aligned'] else 'MISMATCH' if r['match'] is False and r['aligned'] else 'not comparable'}"
                                       for r in context_runs)
                           + "), but the claim's wording states no number they verify")
        elif inferential and plan.get("data_files"):
            reasons.append("the claim rests on a statistical test or model that was not reproduced from the folder's "
                           "data: " + "; ".join(f"'{s[:100]}'" for s in inferential))
        elif ok_checks:
            reasons.append("internally consistent, but no data to recompute the claim")
        else:
            reasons.append("no data, code or checkable numbers in the folder can test this claim")

    several = [r for r in ok_runs if (r.get("definition_fit") or {}).get("status") == "several"]
    if v == VERIFIED and several:
        conf = "Low"
        reasons.append("confidence Low: the paper does not define the metric and several definitions reproduce its "
                       "values (" + ", ".join(dict.fromkeys(n for r in several for n in r["definition_fit"]["fitting"])) + ")")
    if v == VERIFIED and overall == "overreach":
        conf = LOWER[conf]
        reasons.append("confidence lowered: the claim is worded more strongly than the evidence (see Reporting gaps)")
    if v == VERIFIED and overall == "serious_flag":
        conf = LOWER[conf]
        reasons.append("confidence lowered: a serious flag was raised that is not a confirmed design flaw "
                       "(see Reporting gaps)")
    return {
        "claim_id": cid, "verdict": v, "label": LABELS[v], "tier": tier, "tier_label": TIERS[tier],
        "confidence": conf, "checked": note, "reasons": reasons, "inference_overall": overall,
        "data_integrity": [r["files_inconsistent"]["text"] for r in inconsistent],
        "check_ids": [k["id"] for k in checks], "run_ids": [r["target_id"] for r in own_runs],
        "context_run_ids": [r["target_id"] for r in all_runs if r not in own_runs],
        "comparison_ids": [x["comparison_id"] for x in comp_runs],
        "coverage": {"claim_numbers": cov["claim_numbers"], "reproduced": cov["matched"], "not_reproduced": cov["missing"]},
    }


def _blocking(own_runs, ok_runs, cov) -> list[dict]:
    """Own targets that block Verified: any that did not match, unless it was merely not comparable (match None) AND
    every number it reports is already reproduced by other evidence (e.g. derived in code from reproduced counts)."""
    out = []
    for r in own_runs:
        if r in ok_runs:
            continue
        if r["match"] is None and all(contains(cov["matched"], x) for x in numbers(r["reported"], skip_labels=False)):
            continue
        out.append(r)
    return out


def coverage(claim: dict, own_runs: list[dict]) -> dict:
    """Which of the claim's numbers are reproduced by an aligned, matching recomputation of that number.
    For 'k of n' the n counts as reproduced when the alignment guard confirmed the denominator."""
    cn = claim_numbers(claim)
    matched: list[float] = []
    unconfirmed = []
    for r in own_runs:
        if r["match"] is True and r["pointer_verified"] and r["aligned"]:
            for x in numbers(r["reported"], skip_labels=False):
                if not contains(matched, x):
                    matched.append(x)
        elif r["match"] is True:
            unconfirmed.append(r["target_id"])
    # 'k of n' counts its n as reproduced when a matching, aligned run that reproduced k used exactly n (n_used == n)
    derived = {}
    ok = [r for r in own_runs if r["match"] is True and r["pointer_verified"] and r["aligned"]]
    quote = " ".join((claim.get("quote") or "").split())
    for x in cn:
        if contains(matched, x) or x != int(x):
            continue
        for r in ok:
            nu = r.get("n_used")
            if isinstance(nu, (int, float)) and int(nu) == int(x) and any(
                    re.search(rf"\b{re.escape(f'{k:g}')}\s*(?:of|/|out of)\s*{int(x):,}\b|"
                              rf"\b{re.escape(f'{k:g}')}\s*(?:of|/|out of)\s*{int(x)}\b", quote)
                    for k in matched if k == int(k)):
                derived[x] = f"{int(x)} is the denominator a reproduced count used ({r['target_id']}: n = {int(nu)})"
                break
    for x in cn:
        if not contains(matched, x) and x not in derived:
            d = derive_threshold(claim.get("quote", ""), x, matched)
            if d:
                derived[x] = d
    return {"claim_numbers": cn, "matched": [x for x in cn if contains(matched, x) or x in derived],
            "missing": [x for x in cn if not contains(matched, x) and x not in derived], "unconfirmed": unconfirmed,
            "derived": list(derived.values())}


def concern_key(item: str, quote: str) -> str:
    """One concern per paper: same checklist item + same source passage (also links section 3 to section 5a)."""
    return f"{item}|{norm(quote)[:60]}"


def problems(S: dict) -> list[dict]:
    """Documented problems (with pointers): failed/ambiguous checks, data mismatches, quoted concerns incl. overreach."""
    out = []
    for k in S.get("checks", []):
        if k["result"] in ("inconsistent", "ambiguous"):
            out.append({"type": "numbers", "severity": "error" if k["result"] == "inconsistent" else "reporting",
                        "text": k["detail"], "quote": k["quote"], "doc": k["doc"], "page": k["page"], "ref": k["id"]})
    for r in S.get("runs", []):
        # Only aligned mismatches are problems of the paper; unaligned ones are limits of our recomputation.
        if r["match"] is False and r["pointer_verified"] and r["aligned"]:
            out.append({"type": "data", "severity": "error",
                        "text": f"{r['description']}: {r['detail']}",
                        "quote": r["reported_quote"], "doc": r["doc"], "page": r["page"], "ref": r["target_id"],
                        "file": r["file"], "table": r["table"]})
    for r in S.get("runs", []):
        fi = r.get("files_inconsistent")
        if fi:
            out.append({"type": "data_inconsistency", "severity": "serious (data integrity)", "claims": [r["claim_id"]],
                        "text": f"[{r['claim_id']}] data files inconsistent: {fi['text']}",
                        "quote": r["reported_quote"], "doc": r["doc"], "page": r["page"], "ref": r["target_id"],
                        "file": fi["file_a"], "table": r.get("table")})
    # Each concern once per paper: same checklist item + same source passage = one entry listing every claim it affects.
    merged: dict[tuple, dict] = {}
    for cid, inf in (S.get("inference") or {}).items():
        for p in inf["points"]:
            if p["status"] in ("concern", "serious") and p.get("quote_verified") and p.get("explanation"):
                sev = ("concern" if p["status"] != "serious"
                       else "serious" if p.get("confirmed") and p["item"] in MAJOR_ITEMS
                       else "concern (confirmed)" if p.get("confirmed")
                       else "concern (serious flag not confirmed)")
                key = concern_key(p["item"], p["quote"])
                m = merged.get(key)
                if m is None:
                    merged[key] = {"type": "overreach" if p["item"] == "overreach" else "inference",
                                   "severity": sev, "item": p["item"],
                                   "explanation": p["explanation"], "quote": p["quote"], "doc": p["doc"], "page": p["page"],
                                   "claims": [cid], "extra_citations": list(p.get("extra_citations", []))}
                else:
                    if cid not in m["claims"]:
                        m["claims"].append(cid)
                    if SEV_RANK[sev] > SEV_RANK[m["severity"]]:
                        m["severity"] = sev
                    if len(p["quote"]) > len(m["quote"]):
                        m["quote"] = p["quote"]
    for m in merged.values():
        out.append({"type": m["type"], "severity": m["severity"], "claims": m["claims"], "ref": ", ".join(m["claims"]),
                    "item": m["item"], "quote_key": concern_key(m["item"], m["quote"]), "explanation": m["explanation"],
                    "text": f"[{', '.join(m['claims'])}] {m['item'].replace('_', ' ')}: {m['explanation']}",
                    "quote": m["quote"], "doc": m["doc"], "page": m["page"], "extra_citations": m["extra_citations"]})
    from .errata import errata_problems
    out += errata_problems(S)
    return out


def recommend(S: dict) -> dict:
    vs = S["verdicts"]
    core_ids = {c["id"] for c in S["claims"] if c["importance"] == "core"} or {c["id"] for c in S["claims"]}
    core = [v for v in vs if v["claim_id"] in core_ids]
    if not core:
        # Never "Accept" an unreviewed paper: all([]) would be True.
        return {"recommendation": "Not determined (review incomplete)", "confidence": "Low",
                "rule": "no main claims could be extracted and assessed; see Data and code check for the failed steps"}
    n = len(core)
    n_contra = sum(v["verdict"] == CONTRADICTED for v in core)
    n_cannot = sum(v["verdict"] == CANNOT for v in core)
    serious = any(v["inference_overall"] == "serious_flaw" for v in core)
    overreach = any(v["inference_overall"] == "overreach" for v in core)
    unconfirmed = any(v["inference_overall"] == "serious_flag" for v in core)
    data_issue = any(v.get("data_integrity") for v in core)
    probs = S.get("problems", [])
    if n_contra >= n / 2:
        rec, why = "Reject", f"{n_contra} of {n} core claims contradicted"
    elif n_contra or serious or data_issue:
        rec, why = "Major revision", ("a core claim is contradicted" if n_contra
                                      else "serious design flaw on a core claim, confirmed by a targeted check with a verified quote"
                                      if serious else
                                      "data integrity: the folder's data files disagree with each other on a core claim's numbers")
    elif all(v["verdict"] == VERIFIED for v in core) and not probs:
        rec, why = "Accept", "all core claims verified, no documented problems"
    else:
        rec, why = "Minor revision", "no core claim contradicted; remaining issues are reporting gaps, overreach or unassessable claims"
    tiers = Counter(v["tier"] if v["verdict"] != CANNOT else 4 for v in core)
    top = max(tiers, key=lambda t: (tiers[t], -t))
    conf = CONF_BY_TIER[top]
    if n_cannot == n:   # nothing could be assessed: Low confidence
        conf = "Low"
        why = (f"none of the {n} core claims could be assessed from the folder; "
               + ("a serious design flaw on a core claim, confirmed by a targeted check with a verified quote" if serious
                  else "the folder's data files disagree with each other on a core claim's numbers" if data_issue
                  else "no contradiction or confirmed serious flaw found"))
    if overreach:
        conf = LOWER[conf]
        why += "; confidence lowered for overreach in a core claim"
    if unconfirmed:
        conf = LOWER[conf]
        why += ("; confidence lowered: a serious flag on a core claim is not a confirmed design flaw "
                "(unconfirmed, or overreach/reporting; see Reporting gaps)")
    if S.get("failures"):
        conf = LOWER[conf]
        why += "; confidence lowered because a pipeline step failed"
    return {"recommendation": rec, "confidence": conf, "rule": why}


def decide(S: dict) -> None:
    S["verdicts"] = [claim_verdict(c, S) for c in S.get("claims", [])]
    S["problems"] = problems(S)
    S["recommendation"] = recommend(S)
    # Report-only, added AFTER the recommendation: input files the code reads that nobody provides.
    from .inputs import missing_input_problems
    S["problems"] += missing_input_problems(S)
