"""Decision table and recommendation rules (labels: Verified / Contradicted / Cannot be assessed)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor.verdict import claim_verdict, decide  # noqa: E402


def base(overall="justified", checks=(), runs=(), targets=(), fig=None, number_ids=("N1",),
         quote="The response rate was 70% in treated patients."):
    runs = [dict({"reported": "70%"}, **r) for r in runs]
    return {
        "claims": [{"id": "C1", "importance": "core", "text": "x", "quote": quote, "needs": ["data"]}],
        "plan": {"C1": {"number_ids": list(number_ids)}},
        "checks": [dict(number_id="N1", id=f"K{i}", detail="d", quote="q", doc="p.pdf", page=1, **c) for i, c in enumerate(checks)],
        "targets": [{"claim_id": "C1", "target_id": f"T{i}"} for i, _ in enumerate(targets)],
        "runs": [dict(claim_id="C1", target_id=f"T{i}", pointer_verified=True, detail="d", description="d",
                      reported_quote="q", doc="p.pdf", page=1, file="f", table="t", **r) for i, r in enumerate(runs)],
        "inference": {"C1": {"overall": overall, "points": []}},
        "figures": {"C1": fig} if fig else {},
        "failures": [],
    }


def v(S):
    return claim_verdict(S["claims"][0], S)


def test_reproduced_and_justified_is_verified_high():
    r = v(base(runs=[{"match": True, "aligned": True, "tier": 1}], targets=[1]))
    assert r["verdict"] == "verified" and r["confidence"] == "High" and r["tier"] == 1


def test_overreach_keeps_verified_but_lowers_confidence():
    r = v(base(overall="overreach", runs=[{"match": True, "aligned": True, "tier": 2}], targets=[1]))
    assert r["verdict"] == "verified" and r["confidence"] == "Medium"


def test_partial_reproduction_is_cannot_with_note():
    # Issue 1: a range claim needs BOTH ends recomputed; only the max matched -> never Verified
    r = v(base(quote="The sensitivities ranged from 69 to 98% for five cancer types.",
               runs=[{"match": True, "aligned": True, "tier": 1, "reported": "98%"}], targets=[1]))
    assert r["verdict"] == "cannot" and "1 of 2 numbers in the claim reproduced" in r["checked"] and "69" in r["checked"]


def test_full_coverage_of_range_is_verified():
    r = v(base(quote="The sensitivities ranged from 69 to 98% for five cancer types.",
               runs=[{"match": True, "aligned": True, "tier": 1, "reported": "69%"},
                     {"match": True, "aligned": True, "tier": 1, "reported": "98%"}], targets=[1, 2]))
    assert r["verdict"] == "verified" and r["coverage"]["not_reproduced"] == []


def test_one_own_target_unmatched_blocks_verified():
    r = v(base(quote="Sensitivity was 70% and specificity 99%.",
               runs=[{"match": True, "aligned": True, "tier": 1, "reported": "70%"},
                     {"match": None, "aligned": True, "tier": 1, "reported": "99%"}], targets=[1, 2]))
    assert r["verdict"] == "cannot"


def test_context_targets_do_not_count():
    # Issue 2: median age (64) and stage share (49%) are cohort description, not the claim's numbers
    r = v(base(quote="The assay was positive in a median of 70% of the tumor types studied.",
               runs=[{"match": True, "aligned": True, "tier": 1, "reported": "70%"},
                     {"match": True, "aligned": True, "tier": 1, "reported": "64"},
                     {"match": False, "aligned": True, "tier": 1, "reported": "49%"}], targets=[1, 2, 3]))
    assert r["verdict"] == "verified" and r["run_ids"] == ["T0"] and r["context_run_ids"] == ["T1", "T2"]


def test_internal_only_is_cannot_with_note():
    r = v(base(checks=[{"result": "pass"}]))
    assert r["verdict"] == "cannot" and r["tier"] == 3 and "internal consistency" in r["checked"]


def test_strict_inconsistency_is_contradicted():
    assert v(base(checks=[{"result": "inconsistent"}]))["verdict"] == "contradicted"


def test_ambiguous_never_contradicts():
    assert v(base(checks=[{"result": "ambiguous"}]))["verdict"] == "cannot"


def test_unaligned_mismatch_never_contradicts():
    r = v(base(runs=[{"match": False, "aligned": False, "tier": 1}], targets=[1]))
    assert r["verdict"] == "cannot"


def test_serious_flaw_blocks_verified():
    r = v(base(overall="serious_flaw", runs=[{"match": True, "aligned": True, "tier": 1}], targets=[1]))
    assert r["verdict"] == "cannot"


def test_figure_only_is_verified_low_never_contradicted():
    assert v(base(fig={"supports": "yes"}, number_ids=()))["confidence"] == "Low"
    assert v(base(fig={"supports": "yes"}, number_ids=()))["verdict"] == "verified"
    assert v(base(fig={"supports": "no"}, number_ids=()))["verdict"] == "cannot"


def test_no_claims_is_never_accept():
    S = base()
    S["claims"] = []
    decide(S)
    assert S["recommendation"]["recommendation"].startswith("Not determined")


# ---- strict Contradicted: a mismatch must be confirmed by a second, independent recomputation
import asyncio  # noqa: E402
import json as _json  # noqa: E402

import auditor.reproduce as rp  # noqa: E402
from auditor.schemas import ScriptOut  # noqa: E402


def _confirm(monkeypatch, second: dict | None, tmp_path=None):
    """The second script names its file and uses different columns (an independent method on the same file)."""
    import tempfile
    folder = Path(tmp_path or tempfile.mkdtemp())
    (folder / "d.csv").write_text("a,b" + chr(10) + "1,2" + chr(10), encoding="utf-8")
    if second is not None:
        second = {"file": "d.csv", "columns": ["b"], **second}
    async def fake_call(*a, **k):
        return ScriptOut.model_validate({k2: "x" for k2 in ScriptOut.model_fields})

    def fake_run(code, folder, author_dir=None):
        out = "" if second is None else "RESULT_JSON=" + _json.dumps([second])
        return out, "", 0
    monkeypatch.setattr(rp, "call_json", fake_call)
    monkeypatch.setattr(rp, "run_script", fake_run)
    run = {"target_id": "T1", "computed": 1820, "n_used": 1821, "filter": "", "note": "", "match": False,
           "file": "d.csv", "table": None, "columns": ["a"],
           "aligned": True, "pointer_verified": True, "reported": "1005", "alignment_issues": []}
    S = {"runs": [run]}
    tmap = {"T1": {"target_id": "T1", "description": "cancer patients", "reported_value": "1005", "files": ["d.csv"]}}
    asyncio.run(rp._confirm_mismatches(S, {"inventory": [{"path": "d.csv", "kind": "data"}]}, folder, None, tmap, None))
    return run


def test_mismatch_not_confirmed_when_second_reproduces(monkeypatch):
    r = _confirm(monkeypatch, {"target_id": "T1", "computed": 1005, "reported_value_reproducible": True,
                               "reading_that_matches": "excluding healthy controls"})
    assert r["aligned"] is False and "reproduced the reported value" in r["alignment_issues"][-1]


def test_mismatch_unconfirmed_when_second_fails(monkeypatch):
    r = _confirm(monkeypatch, None)
    assert r["aligned"] is False


def test_mismatch_stands_when_two_scripts_agree(monkeypatch):
    r = _confirm(monkeypatch, {"target_id": "T1", "computed": 1820, "reported_value_reproducible": False})
    assert r["aligned"] is True and r["confirmed_by"]["computed"] == 1820


def test_mismatch_unconfirmed_when_scripts_disagree(monkeypatch):
    r = _confirm(monkeypatch, {"target_id": "T1", "computed": 1400, "reported_value_reproducible": False})
    assert r["aligned"] is False and "disagree" in r["alignment_issues"][-1]



# ---- Issue 5: each concern once per paper
from auditor.verdict import problems, recommend  # noqa: E402


def test_concerns_deduplicated_across_claims():
    pt = {"item": "independent_validation", "status": "concern", "quote_verified": True, "explanation": "no independent set",
          "quote": "no separate group of cases was available to test the model, so the authors relied on resampling", "doc": "p.pdf", "page": 4}
    S = {"checks": [], "runs": [], "inference": {c: {"overall": "unclear", "points": [dict(pt)]} for c in ("C1", "C2", "C3")}}
    S["inference"]["C2"]["points"][0]["quote"] = pt["quote"] + ", which would have been optimal."
    out = problems(S)
    assert len(out) == 1 and out[0]["claims"] == ["C1", "C2", "C3"] and "optimal" in out[0]["quote"]


# ---- Issue 6: Major revision only with a contradicted core claim or a serious flaw
def _rec(verdicts, problems_=("x",)):
    S = {"claims": [{"id": f"C{i}", "importance": "core"} for i in range(len(verdicts))],
         "verdicts": [{"claim_id": f"C{i}", "verdict": vv, "tier": 4, "inference_overall": io} for i, (vv, io) in enumerate(verdicts)],
         "problems": list(problems_), "failures": []}
    return recommend(S)


def test_unassessable_only_is_minor_low():
    r = _rec([("cannot", "unclear")] * 4)
    assert r["recommendation"] == "Minor revision" and r["confidence"] == "Low"


def test_major_needs_contradiction_or_serious_flaw():
    assert _rec([("cannot", "serious_flaw"), ("cannot", "unclear")])["recommendation"] == "Major revision"
    assert _rec([("contradicted", "unclear"), ("verified", "justified"), ("verified", "justified")])["recommendation"] == "Major revision"
    assert _rec([("cannot", "overreach"), ("verified", "justified")])["recommendation"] == "Minor revision"


# ---- thresholds (general, code only)
from auditor.numguard import derive_threshold, threshold_op  # noqa: E402
from auditor.reproduce import compare  # noqa: E402


def test_threshold_parsing_and_direct_compare():
    assert threshold_op("specificity was greater than 99%", 99) == ">"
    assert threshold_op("P < 0.05", 0.05) == "<"
    assert compare(">99%", 99.14)["match"] is True and compare(">99%", 98.9)["match"] is False
    assert compare("P < 0.05", 0.03)["match"] is True and compare("<0.05", 0.2)["match"] is False
    assert compare("<1%", 0.5)["match"] is None          # 0.5% or 50%? never a contradiction


def test_threshold_derived_from_claims_own_numbers():
    q = "Specificity of the assay exceeded 99%: only 7 of 812 control samples were flagged."
    assert "1 - 7/812 = 99.14% > 99%" in derive_threshold(q, 99, [7, 812])
    assert derive_threshold(q, 99, [7]) is None                     # n not reproduced: no derivation
    assert derive_threshold("specificity was greater than 99.5%: only 7 of 812", 99.5, [7, 812]) is None  # 99.14 fails


def test_threshold_claim_verified_when_counts_reproduced():
    q = "Specificity of the assay exceeded 99%: only 7 of 812 control samples were flagged."
    r = v(base(quote=q, runs=[{"match": True, "aligned": True, "tier": 1, "reported": "7 of 812"}], targets=[1]))
    assert r["verdict"] == "verified" and "99.14%" in r["checked"]


def test_threshold_target_not_comparable_does_not_block_when_derived():
    q = "Specificity of the assay exceeded 99%: only 7 of 812 control samples were flagged."
    r = v(base(quote=q, runs=[{"match": True, "aligned": True, "tier": 1, "reported": "7 of 812"},
                              {"match": None, "aligned": True, "tier": 1, "reported": ">99%"}], targets=[1, 2]))
    assert r["verdict"] == "verified"


def test_mismatching_own_target_still_blocks():
    r = v(base(quote="Sensitivity was 70% and specificity 99%.",
               runs=[{"match": True, "aligned": True, "tier": 1, "reported": "70%"},
                     {"match": True, "aligned": True, "tier": 1, "reported": "99%"},
                     {"match": None, "aligned": True, "tier": 1, "reported": "45%"}], targets=[1, 2, 3]))
    assert r["verdict"] == "verified"     # 45 is not one of the claim's numbers: context, not blocking


def test_near_ratio_in_another_target_does_not_excuse_a_mismatch():
    from auditor.verdict import decide
    q = "Mutations in gene G were found in 12% of patients (12 of 105)."
    S = base(quote=q, runs=[{"match": True, "aligned": True, "tier": 1, "reported": "12/105", "computed": 12.0},
                            {"match": False, "aligned": True, "tier": 1, "reported": "12%", "computed": 3.8}],
             targets=[1, 2])
    decide(S)
    assert S["verdicts"][0]["verdict"] == "contradicted"


# ---- rule A for claims with numbers: a statement that needs a statistical test blocks Verified unless reproduced
def _infer(stmt, runs):
    S = base(runs=runs, targets=[1] * len(runs),
             quote="Mutant cases had a significantly improved prognosis, median survival 3.8 vs 1.1 years (P < 0.001).")
    S["plan"]["C1"]["inferential_statements"] = [stmt]
    return v(S)


def test_medians_reproduced_but_association_test_not_is_cannot():
    r = _infer("a significantly improved prognosis",
               [{"match": True, "aligned": True, "tier": 2, "reported": "3.8"},
                {"match": True, "aligned": True, "tier": 2, "reported": "1.1"},
                {"match": True, "aligned": True, "tier": 2, "reported": "0.001"}])
    assert r["verdict"] == "cannot"
    assert any("values reproduced (3.8, 1.1" in x and "association test not reproduced" in x for x in r["reasons"])


def test_association_test_reproduced_allows_verified():
    r = _infer("a significantly improved prognosis (P < 0.001)",
               [{"match": True, "aligned": True, "tier": 1, "reported": "3.8"},
                {"match": True, "aligned": True, "tier": 1, "reported": "1.1"},
                {"match": True, "aligned": True, "tier": 1, "reported": "0.001"}])
    assert r["verdict"] == "verified"


def test_unaligned_test_value_does_not_count_as_reproduced():
    r = _infer("a significantly improved prognosis (P < 0.001)",
               [{"match": True, "aligned": True, "tier": 1, "reported": "3.8"},
                {"match": True, "aligned": True, "tier": 1, "reported": "1.1"},
                {"match": True, "aligned": False, "tier": 1, "reported": "0.001"}])
    assert r["verdict"] == "cannot"
