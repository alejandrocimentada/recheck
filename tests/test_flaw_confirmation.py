"""A serious design flaw triggers Major revision only if it is on a core claim and passes a targeted confirmation
call (yes + a supporting sentence that passes the quote check). Otherwise it is a reporting gap that lowers confidence."""
import asyncio

import auditor.inference as inference
from auditor.inference import apply_confirmation, confirm_flaws
from auditor.schemas import FlawConfirmation
from auditor.verdict import problems, recommend

PAGE = ("Participants were recruited from a single clinic. We did not adjust for age or smoking status. "
        "The association remained after adjustment for sex.")
ING = {"docs": [{"doc": "paper.pdf", "role": "paper", "pages": [{"page": 3, "text": PAGE}]}]}


def _point(status="serious"):
    return {"item": "confounding", "status": status, "quote_verified": True, "explanation": "age and smoking not adjusted",
            "quote": "We did not adjust for age or smoking status.", "doc": "paper.pdf", "page": 3}


def _S(importance="core"):
    return {"ing": ING, "failures": [],
            "claims": [{"id": "C1", "text": "Exposure X raises risk of Y.", "importance": importance},
                       {"id": "C2", "text": "Other.", "importance": "core" if importance != "core" else "secondary"}],
            "inference": {"C1": {"overall": "serious_flaw", "points": [_point()]}}}


def _run(S, monkeypatch, answer):
    calls = []

    async def fake(prompt, schema, **k):
        calls.append(k["step"])
        assert schema is FlawConfirmation and "Exposure X raises risk of Y." in prompt
        return FlawConfirmation(**answer)
    monkeypatch.setattr(inference, "call_json", fake)
    asyncio.run(confirm_flaws(S, ledger=None))
    return calls


def _rec(S, verdict="cannot"):
    S["verdicts"] = [{"claim_id": c, "verdict": verdict, "tier": 4, "inference_overall": S["inference"].get(c, {}).get("overall", "justified")}
                     for c in ("C1", "C2")]
    S["problems"] = problems({**S, "runs": [], "checks": []})
    return recommend(S)


def test_confirmed_flaw_on_core_claim_is_major(monkeypatch):
    S = _S()
    calls = _run(S, monkeypatch, {"undermines": "yes", "sentence": "We did not adjust for age or smoking status.",
                                  "doc": "paper.pdf", "page": 3, "reason": "unadjusted confounders"})
    assert calls == ["7_confirm_flaw"]
    assert S["inference"]["C1"]["overall"] == "serious_flaw" and S["inference"]["C1"]["points"][0]["confirmed"]
    r = _rec(S)
    assert r["recommendation"] == "Major revision" and "confirmed" in r["rule"]
    assert S["problems"][0]["severity"] == "serious"


def test_rejected_flag_stays_reporting_gap_and_lowers_confidence(monkeypatch):
    S = _S()
    _run(S, monkeypatch, {"undermines": "no", "sentence": "The association remained after adjustment for sex.",
                          "doc": "paper.pdf", "page": 3, "reason": "partly adjusted"})
    assert S["inference"]["C1"]["overall"] == "serious_flag"
    S2 = _S(); S2["inference"]["C1"]["overall"] = "justified"
    base_conf = _rec(S2, verdict="verified")["confidence"]
    r = _rec(S, verdict="verified")
    assert r["recommendation"] == "Minor revision" and "not a confirmed design flaw" in r["rule"]
    assert ["High", "Medium", "Low"].index(r["confidence"]) > ["High", "Medium", "Low"].index(base_conf) or r["confidence"] == "Low"
    assert S["problems"][0]["severity"] == "concern (serious flag not confirmed)"


def test_yes_with_unverifiable_sentence_is_not_confirmed(monkeypatch):
    S = _S()
    _run(S, monkeypatch, {"undermines": "yes", "sentence": "The authors ignored every confounder.",   # not in the paper
                          "doc": "paper.pdf", "page": 3, "reason": "x"})
    assert S["inference"]["C1"]["overall"] == "serious_flag"
    assert _rec(S)["recommendation"] == "Minor revision"


def test_no_call_for_non_core_claim(monkeypatch):
    S = _S(importance="secondary")
    calls = _run(S, monkeypatch, {"undermines": "yes", "sentence": "x", "doc": "paper.pdf", "page": 3, "reason": "x"})
    assert calls == [] and S["inference"]["C1"]["overall"] == "serious_flag"
    assert _rec(S)["recommendation"] == "Minor revision"


def test_no_call_when_nothing_flagged(monkeypatch):
    S = _S(); S["inference"]["C1"] = {"overall": "overreach", "points": [_point("concern")]}
    assert _run(S, monkeypatch, {"undermines": "yes", "sentence": "x", "doc": "d", "page": 1, "reason": "x"}) == []
    assert S["inference"]["C1"]["overall"] == "overreach"


def test_failed_call_leaves_flag_unconfirmed(monkeypatch):
    S = _S()

    async def boom(*a, **k):
        raise RuntimeError("provider down")
    monkeypatch.setattr(inference, "call_json", boom)
    asyncio.run(confirm_flaws(S, ledger=None))
    assert S["inference"]["C1"]["overall"] == "serious_flag"
    assert any(f["step"] == "7_confirm_flaw" for f in S["failures"])


def test_apply_confirmation_is_idempotent():
    inf = {"C1": {"overall": "serious_flaw", "points": [_point()]}}
    apply_confirmation(inf, {("C1", 0): {"undermines": "yes", "quote_verified": True}})
    apply_confirmation(inf, {})        # runner safety pass must not undo a confirmation
    assert inf["C1"]["overall"] == "serious_flaw"


# ---- only design items count; page window; per-paper cap
def _S_items(items, pages=None):
    S = _S()
    S["inference"]["C1"]["points"] = [dict(_point(), item=it, page=(pages or {}).get(it, 3)) for it in items]
    return S


def test_confirmed_overreach_alone_is_not_major_and_becomes_question(monkeypatch):
    from auditor.dossier import finalize_text
    S = _S_items(["overreach"])
    _run(S, monkeypatch, {"undermines": "yes", "sentence": "We did not adjust for age or smoking status.",
                          "doc": "paper.pdf", "page": 3, "reason": "too strong"})
    assert S["inference"]["C1"]["points"][0]["confirmed"] and S["inference"]["C1"]["overall"] == "serious_flag"
    r = _rec(S)
    assert r["recommendation"] == "Minor revision"
    assert S["problems"][0]["severity"] == "concern (confirmed)"
    S["questions"] = []
    finalize_text(S)
    assert any(q["claim_id"] == "C1" and "We did not adjust" in q["question"] for q in S["questions"])


def test_confirmed_design_item_stands_on_its_own(monkeypatch):
    S = _S_items(["independent_validation", "overreach"])
    _run(S, monkeypatch, {"undermines": "yes", "sentence": "We did not adjust for age or smoking status.",
                          "doc": "paper.pdf", "page": 3, "reason": "x"})
    assert S["inference"]["C1"]["overall"] == "serious_flaw" and _rec(S)["recommendation"] == "Major revision"


def test_confirmation_sends_only_cited_pages_and_neighbours(monkeypatch):
    S = _S()
    S["ing"] = {"docs": [{"doc": "paper.pdf", "role": "paper",
                          "pages": [{"page": n, "text": f"PAGETEXT{n} " + (PAGE if n == 3 else "")} for n in range(1, 9)]}]}
    seen = []

    async def fake(prompt, schema, **k):
        seen.append(prompt)
        return FlawConfirmation(undermines="no", sentence="", doc="paper.pdf", page=3, reason="x")
    monkeypatch.setattr(inference, "call_json", fake)
    asyncio.run(confirm_flaws(S, ledger=None))
    assert len(seen) == 1
    assert all(f"PAGETEXT{n} " in seen[0] for n in (2, 3, 4))
    assert not any(f"PAGETEXT{n} " in seen[0] for n in (1, 5, 6, 7, 8))


def test_at_most_two_calls_per_paper_design_items_first(monkeypatch):
    S = _S_items(["overreach", "multiple_comparisons", "confounding", "design_population"])
    items = []

    async def fake(prompt, schema, **k):
        items.append(next(it for it in ("overreach", "multiple_comparisons", "confounding", "design_population")
                          if f"FLAGGED CHECKLIST ITEM: {it}\n" in prompt))
        return FlawConfirmation(undermines="no", sentence="", doc="paper.pdf", page=3, reason="x")
    monkeypatch.setattr(inference, "call_json", fake)
    asyncio.run(confirm_flaws(S, ledger=None))
    assert sorted(items) == ["confounding", "design_population"]
    assert all("confirmation" in p for p in S["inference"]["C1"]["points"])


# ---- data integrity comes only from code findings, never from the model
def test_model_cannot_raise_data_integrity():
    assert "data_integrity" not in inference.MAJOR_ITEMS
    inf = {"C1": {"overall": "serious_flaw", "points": [dict(_point(), item="data_integrity")]}}
    apply_confirmation(inf, {("C1", 0): {"undermines": "yes", "quote_verified": True}})
    assert inf["C1"]["overall"] == "serious_flag"


def test_code_found_file_inconsistency_on_core_claim_is_major():
    from auditor.verdict import claim_verdict
    run = {"claim_id": "C1", "target_id": "T0", "pointer_verified": True, "aligned": True, "match": True, "tier": 1,
           "reported": "70%", "detail": "d", "description": "d", "reported_quote": "q", "doc": "paper.pdf", "page": 3,
           "file": "a.csv", "table": "t",
           "files_inconsistent": {"text": "a.csv gives 70%, b.csv gives 64%", "file_a": "b.csv"}}
    S = {"claims": [{"id": "C1", "importance": "core", "text": "x", "quote": "The response rate was 70%.", "needs": ["data"]}],
         "plan": {"C1": {"number_ids": ["N1"]}}, "checks": [], "targets": [{"claim_id": "C1", "target_id": "T0"}],
         "runs": [run], "inference": {"C1": {"overall": "justified", "points": []}}, "figures": {}, "failures": []}
    v = claim_verdict(S["claims"][0], S)
    assert v["verdict"] == "cannot" and v["data_integrity"]
    S["verdicts"] = [v]
    S["problems"] = problems(S)
    r = recommend(S)
    assert r["recommendation"] == "Major revision" and "data files disagree" in r["rule"]
    assert any(p["severity"] == "serious (data integrity)" for p in S["problems"])
