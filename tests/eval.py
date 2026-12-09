"""Evaluate a run against tests/expected.json (never read by the pipeline).
Usage: python tests/eval.py <run_output_dir>

Reports four numbers, kept apart on purpose (decided 8 Dec):
  (a) claims found: expected claims the run extracted (adjudicated pairs count);
  (b) strict agreement: among expected claims with a single acceptable label, how many got exactly that label.
      Claims that accept either Verified or Cannot be assessed are left out: for them "agreement" only measures
      extraction plus the absence of a false accusation, so it is never presented as accuracy;
  (c) recomputed values: matched, not comparable (grouped by reason) and mismatched (like-for-like), over every
      paper in the run folder;
  (d) Contradicted verdicts, and how many were false (on an expected claim that does not accept Contradicted);
      Contradicted verdicts on claims outside the reference set are listed for hand review.
Also: expected flags found and the ledger (time/cost per paper).

An expected claim the matcher cannot pair is NOT re-scored by editing expected.json: the best candidate pair goes to
tests/adjudications.json as a pending item for a human decision ("same_claim" / "different_claim" + reason).
Only decided "same_claim" items count as matches; pending ones are reported and score as not extracted.

Matching needs the verbatim claim quotes, which come from the competition papers and are not published: the full
expected.json and adjudications.json live in tests/private/ (git-ignored). The public files in tests/ hold the same
ids, pages, labels and decisions with a short paraphrase instead of the quotes."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor.quotes import norm  # noqa: E402

out_dir = Path(sys.argv[1])
REF = Path(__file__).parent / "private"
if not (REF / "expected.json").exists():
    sys.exit("tests/eval.py needs the full reference files (with the papers' quotes) in tests/private/: expected.json "
             "and adjudications.json. They are not published because the quotes come from the competition papers; "
             "tests/expected.json holds the same labels with paraphrases only.")
exp = json.loads((REF / "expected.json").read_text(encoding="utf-8"))
ADJ_FILE = REF / "adjudications.json"
adj = (json.loads(ADJ_FILE.read_text(encoding="utf-8")) if ADJ_FILE.exists() else
       {"about": "Unmatched expected/extracted claim pairs for human review. Set decision to 'same_claim' or "
                 "'different_claim' with a reason, your name and the date. Never edited to fit an output.",
        "items": []})
adj_new = 0


def _pair_key(c):
    return norm(c.get("quote", "")) + "|" + norm(c.get("text", ""))


def adjudicated(pid, e, sys_claims):
    """(claim, item) for a decided same_claim pair present in this run; (None, pending item or None) otherwise."""
    pending = None
    for it in adj["items"]:
        if it["paper"] != pid or it["expected_id"] != e["id"]:
            continue
        for c in sys_claims:
            if _pair_key(c) == it["pair_key"]:
                if it.get("decision") == "same_claim":
                    return c, it
                if not it.get("decision"):
                    pending = it
    return None, pending


def queue(pid, e, c, score, verdict):
    global adj_new
    if c is None or any(it["paper"] == pid and it["expected_id"] == e["id"] and it["pair_key"] == _pair_key(c)
                        for it in adj["items"]):
        return
    adj["items"].append({
        "id": f"A{len(adj['items']) + 1}", "paper": pid, "expected_id": e["id"],
        "expected_claim": e["claim"], "expected_quote": e["quote"], "expected_acceptable": e["acceptable"],
        "extracted_claim_id": c["id"], "extracted_text": c["text"], "extracted_quote": c["quote"],
        "extracted_page": c["page"], "similarity": round(score, 2), "verdict_in_run": verdict,
        "seen_in_run": out_dir.as_posix(), "pair_key": _pair_key(c),
        "status": "pending", "decision": None, "reason": "", "decided_by": "", "decided_on": ""})
    adj_new += 1


def toks(s):
    return set(re.findall(r"[a-z0-9.]+", (s or "").lower())) - {"the", "of", "a", "in", "and", "to", "was", "with", "for", "%"}


def match_claim(e, sys_claims):
    best, score = None, 0.0
    eq = norm(e["quote"])
    for c in sys_claims:
        cq = norm(c["quote"])
        s = 0.0
        if len(eq) >= 12 and (eq in cq or cq in eq):
            s = 1.0
        else:
            a, b = toks(e["claim"]) | toks(e["quote"]), toks(c["text"]) | toks(c["quote"])
            s = len(a & b) / max(1, len(a | b))
            if c["page"] == e["page"]:
                s += 0.1
        if s > score:
            best, score = c, s
    return (best, score) if score >= 0.25 else (None, score)


tot = agree = covered = 0
strict_tot = strict_ok = strict_found = 0
contradicted = []
expected_verdict: dict[tuple, list] = {}    # (paper, system claim id) -> acceptable labels of the matched expected claim
lines = []
for pid, p in exp["papers"].items():
    f = out_dir / pid / "dossier.json"
    if not f.exists():
        lines.append(f"## {pid}: NO DOSSIER (scores zero)")
        tot += len(p["claims"])
        strict_tot += sum(len(e["acceptable"]) == 1 for e in p["claims"])
        continue
    d = json.loads(f.read_text(encoding="utf-8"))
    claims = d.get("main_claims", [])
    verdicts = {v["claim_id"]: v for v in d.get("evidence_check", [])}
    rec = d.get("recommendation") or {}
    lines.append(f"## {pid}  ->  {rec.get('recommendation')} ({rec.get('confidence')}), {len(claims)} claims, "
                 f"{d['ledger']['wall_seconds']} s, {d['ledger']['llm_calls']} calls, ${d['ledger']['estimated_cost_usd']}")
    for e in p["claims"]:
        tot += 1
        single = len(e["acceptable"]) == 1
        strict_tot += single
        c, s = match_claim(e, claims)
        how = ""
        if not c:
            c, item = adjudicated(pid, e, claims)
            if c:
                how = f" (adjudicated {item['id']})"
            else:
                best = max(claims, key=lambda x: match_claim(e, [x])[1], default=None)
                bv = verdicts.get(best["id"], {}).get("verdict") if best else None
                queue(pid, e, best, match_claim(e, [best])[1] if best else 0.0, bv)
                item = adjudicated(pid, e, claims)[1]
                tag = f"; pending {item['id']}: {best['id']} [{bv}]" if item and best else ""
                lines.append(f"- {e['id']} NOT EXTRACTED (best sim {s:.2f}{tag}): {e['claim'][:90]}")
                continue
        covered += 1
        expected_verdict[(pid, c["id"])] = e["acceptable"]
        v = verdicts.get(c["id"], {})
        ok = v.get("verdict") in e["acceptable"]
        agree += ok
        if single:
            strict_found += 1
            strict_ok += ok
        lines.append(f"- {e['id']} -> {c['id']} [{v.get('verdict')}, tier {v.get('tier')}] expected {e['acceptable']} tier {e['expected_tier']}: {'AGREE' if ok else 'DISAGREE'}{how}")
    for v in d.get("evidence_check", []):
        if v["verdict"] == "contradicted":
            contradicted.append((pid, v["claim_id"], v["reasons"]))
    gaps = " ".join(g.get("text", "") for g in d.get("reporting_gaps", [])).lower()
    for fl in p.get("expected_flags", []):
        hit = fl["type"].replace("_", " ") in gaps or any(w in gaps for w in toks(fl["text"]) if len(w) > 6)
        lines.append(f"- flag {fl['type']}: {'found?' if hit else 'MISSING'} (check by hand)")
    fails = d.get("data_and_code_check", {}).get("pipeline_failures", [])
    if fails:
        lines.append(f"- pipeline failures: {[x['step'] for x in fails]}")

print("\n".join(lines))
ADJ_FILE.write_text(json.dumps(adj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
pend = [it for it in adj["items"] if not it.get("decision")]
print(f"\nAdjudications: {len(pend)} pending in tests/private/adjudications.json ({adj_new} new from this run)")


def not_comparable_reason(issues: list[str]) -> str:
    t = " ".join(issues).lower()
    if "could not be read in full" in t:
        return "data file could not be read in full"
    if "adjusted or model-based" in t:
        return "the paper's value is adjusted or model-based; the script computed a crude one"
    if "does not define the metric" in t:
        return "the paper does not define the metric (no tried definition reproduces it)"
    if any(k in t for k in ("denominator", "population", "distinct", "degenerate")):
        return "different population or denominator in the data"
    if "second recomputation" in t or "recomputations disagree" in t:
        return "no independent confirmation (second script not independent, or the two disagree)"
    if "could not match" in t or "note signals" in t:
        return "the script reported it could not match the paper's population or metric"
    return "other: " + (issues[0][:80] if issues else "no reason recorded")


matched = mismatched = 0
nc: dict[str, int] = {}
for rf in sorted(out_dir.glob("*/records.json")):
    for r in json.loads(rf.read_text(encoding="utf-8")).get("runs", []):
        if r.get("match") is True and r.get("aligned"):
            matched += 1
        elif r.get("match") is False and r.get("aligned"):
            mismatched += 1
        else:
            k = not_comparable_reason(r.get("alignment_issues") or [])
            nc[k] = nc.get(k, 0) + 1

false_acc = [(pid, cid) for pid, cid, _ in contradicted
             if (pid, cid) in expected_verdict and "contradicted" not in expected_verdict[(pid, cid)]]
unreviewed = [(pid, cid) for pid, cid, _ in contradicted if (pid, cid) not in expected_verdict]

print("\n=== The four numbers ===")
print(f"(a) Claims found: {covered}/{tot} expected claims extracted (adjudicated pairs count)")
print(f"(b) Strict agreement: {strict_ok}/{strict_tot} expected claims with a single acceptable label got exactly it "
      f"({strict_ok}/{max(1, strict_found)} of those found). {tot - strict_tot} claims accept more than one label and "
      "are not scored here.")
print(f"(c) Recomputed values: {matched} matched, {sum(nc.values())} not comparable, {mismatched} mismatched (like-for-like)")
for k, n in sorted(nc.items(), key=lambda x: -x[1]):
    print(f"      not comparable, {n}: {k}")
print(f"(d) Contradicted verdicts: {len(contradicted)}; false (on an expected claim that does not accept it): "
      f"{len(false_acc)}; outside the reference set, to hand-review: {len(unreviewed)}")
for pid, cid, why in contradicted:
    tag = "FALSE" if (pid, cid) in false_acc else "hand-review" if (pid, cid) in unreviewed else "accepted"
    print(f"- [{tag}] {pid} {cid}: {' | '.join(why)[:300]}")
print(f"\n(Loose agreement, not an accuracy figure: {agree}/{tot}. It counts claims that accept either Verified or "
      "Cannot be assessed, so it mostly measures extraction plus no false accusation.)")
led = out_dir / "ledger.json"
if led.exists():
    L = json.loads(led.read_text(encoding="utf-8"))
    n = max(1, L["papers"])
    print(f"\nLedger: {L['papers']} papers, {L['wall_seconds_total']} s total, {L['llm_calls']} calls, ~${L['estimated_cost_usd']} "
          f"(avg ${L['estimated_cost_usd'] / n:.3f}/paper)")
