"""Directions and rankings ('A larger than B'), metric definitions, and the misread symbol fonts. Synthetic data
from several fields; nothing from the starter papers."""
import asyncio
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from auditor import reproduce  # noqa: E402
from auditor.direction import DEPENDS, HOLDS, REVERSED, TOO_SMALL, TOO_SMALL_NOTE, evaluate, precision  # noqa: E402
from auditor.reproduce import comparison_runs, definition_issue, fit_definitions  # noqa: E402
from auditor.schemas import ScriptOut  # noqa: E402
from auditor.verdict import claim_verdict  # noqa: E402

COMP = {"comparison_id": "D1", "claim_id": "C1", "quote": "site A had the highest yield, followed by B and C",
        "doc": "paper.pdf", "page": 3, "variable": "mean yield per plot (t/ha)", "groups": ["A", "B", "C"],
        "metric_defined_in_paper": True, "paper_precision": "4.2", "reported_uncertainty": "", "files": ["plots.csv"]}


def test_precision_from_the_printed_value():
    assert precision("-0.09") == 0.01 and precision("46.6") == 0.1 and precision("152") == 1 and precision("") is None


def test_order_holds_when_every_step_exceeds_the_precision():
    r = evaluate(COMP, {"values": {"A": 5.0, "B": 4.1, "C": 3.0}})
    assert r["status"] == HOLDS


def test_step_within_the_precision_is_too_small_to_confirm():
    comp = dict(COMP, paper_precision="-0.09", groups=["X", "Y", "Z"])
    r = evaluate(comp, {"values": {"X": 0.078, "Y": 0.077, "Z": 0.064}})
    assert r["status"] == TOO_SMALL and r["detail"].startswith(TOO_SMALL_NOTE)


def test_step_within_the_reported_uncertainty_is_too_small_to_confirm():
    comp = dict(COMP, reported_uncertainty="±0.25 (SE)", groups=["A", "B"])
    assert evaluate(comp, {"values": {"A": 3.2, "B": 3.0}})["status"] == TOO_SMALL
    assert evaluate(comp, {"values": {"A": 3.6, "B": 3.0}})["status"] == HOLDS


def test_clearly_reversed_order_is_reported_as_reversed():
    assert evaluate(COMP, {"values": {"A": 3.0, "B": 4.1, "C": 2.0}})["status"] == REVERSED


def test_order_must_hold_under_every_plausible_definition():
    comp = dict(COMP, metric_defined_in_paper=False, groups=["A", "B"])
    agree = {"definitions": {"ratio": {"A": 0.30, "B": 0.10}, "log ratio": {"A": 0.26, "B": 0.09}}}
    r = evaluate(comp, agree)
    assert r["status"] == HOLDS and "all 2 definitions" in r["detail"]
    differ = {"definitions": {"ratio": {"A": 0.30, "B": 0.10}, "difference": {"A": 1.0, "B": 2.0}}}
    assert evaluate(comp, differ)["status"] == DEPENDS


def _claim(quote="Respondents in rural areas reported longer commutes than urban respondents."):
    return {"id": "C1", "importance": "core", "text": quote, "quote": quote}


def _comp_run(status=HOLDS, aligned=True, **kw):
    run = {"comparison_id": "D1", "claim_id": "C1", "quote": "rural areas reported longer commutes than urban respondents",
           "doc": "paper.pdf", "page": 2, "groups": ["rural", "urban"], "status": status, "aligned": aligned,
           "pointer_verified": True, "tier": 1, "detail": f"{status} detail", "alignment_issues": [] if aligned else ["x"],
           "file": "survey.csv", "table": None, "columns": ["area", "commute_min"], "filter": ""}
    run.update(kw)
    return run


def _state(runs, stmts=("rural areas reported longer commutes than urban respondents",), inferential=()):
    return {"runs": [], "checks": [], "comparison_runs": runs,
            "plan": {"C1": {"number_ids": [], "comparative_statements": list(stmts), "inferential_statements": list(inferential)}}}


def test_claim_with_only_a_direction_is_verified_when_it_holds():
    v = claim_verdict(_claim(), _state([_comp_run()]))
    assert v["verdict"] == "verified" and v["tier"] == 1


def test_too_small_difference_gives_cannot_with_the_note():
    run = _comp_run(TOO_SMALL, detail=TOO_SMALL_NOTE + ": claimed rural > urban; computed rural 31.2 > urban 31.1")
    v = claim_verdict(_claim(), _state([run]))
    assert v["verdict"] == "cannot" and TOO_SMALL_NOTE in " ".join(v["reasons"])


def test_unconfirmed_reversal_is_cannot_and_a_confirmed_one_is_contradicted():
    unconfirmed = _comp_run(REVERSED, aligned=False, alignment_issues=["the second recomputation is not independent: same file"])
    v = claim_verdict(_claim(), _state([unconfirmed]))
    assert v["verdict"] == "cannot" and "not independent" in " ".join(v["reasons"])
    confirmed = _comp_run(REVERSED, confirmed_by={"values": {"rural": 20, "urban": 30}})
    assert claim_verdict(_claim(), _state([confirmed]))["verdict"] == "contradicted"


def test_direction_does_not_verify_a_claim_that_also_needs_a_test():
    s = _state([_comp_run()], inferential=("significantly longer",))
    v = claim_verdict(_claim("Rural respondents had significantly longer commutes than urban respondents."), s)
    assert v["verdict"] == "cannot" and "statistical test" in " ".join(v["reasons"])


def test_every_comparative_statement_must_be_tested():
    s = _state([_comp_run()], stmts=("rural areas reported longer commutes than urban respondents",
                                     "older respondents owned more cars"))
    v = claim_verdict(_claim(), s)
    assert v["verdict"] == "cannot" and "not every direction" in " ".join(v["reasons"])


def test_related_runs_are_named_instead_of_saying_nothing_was_checked():
    claim = _claim("Soil carbon was higher under forest than under pasture.")
    run = {"target_id": "T2", "claim_id": "C1", "reported": "4.1", "match": True, "aligned": True, "pointer_verified": True,
           "tier": 1, "alignment_issues": [], "detail": ""}
    v = claim_verdict(claim, {"runs": [run], "checks": [], "plan": {"C1": {}}})
    why = " ".join(v["reasons"])
    assert v["verdict"] == "cannot" and "T2 match" in why and "no data" not in why
    assert "related value" in v["checked"]


TARGETS = {"T1": {"target_id": "T1", "claim_id": "C2", "reported_value": "-0.09"},
           "T2": {"target_id": "T2", "claim_id": "C2", "reported_value": "-0.07"},
           "T3": {"target_id": "T3", "claim_id": "C2", "reported_value": "-0.06"}}


def test_a_definition_counts_only_if_it_fits_every_reported_value():
    res = [{"target_id": "T1", "computed": -0.072, "definitions": {"f_over_m": -0.072, "m_over_f": -0.078}},
           {"target_id": "T2", "computed": -0.071, "definitions": {"f_over_m": -0.071, "m_over_f": -0.077}},
           {"target_id": "T3", "computed": -0.059, "definitions": {"f_over_m": -0.059, "m_over_f": -0.064}}]
    fits = fit_definitions(res, TARGETS)
    assert fits["T2"]["status"] == "none"              # T2, T3 fit one reading, T1 neither: no definition fits
    assert "no single definition" in definition_issue(fits["T2"])


def test_one_fitting_definition_is_used_and_several_give_low_confidence():
    res = [{"target_id": "T1", "computed": -0.08, "definitions": {"a": -0.084, "b": -0.091}},
           {"target_id": "T2", "computed": -0.06, "definitions": {"a": -0.072, "b": -0.069}}]
    fits = fit_definitions(res, TARGETS)
    assert fits["T1"]["status"] == "one" and fits["T1"]["fitting"] == ["b"] and res[0]["computed"] == -0.091
    res = [{"target_id": "T1", "computed": -0.09, "definitions": {"a": -0.088, "b": -0.091}}]
    assert fit_definitions(res, TARGETS)["T1"]["status"] == "several"
    claim = {"id": "C2", "importance": "core", "text": "index -0.09", "quote": "index of -0.09"}
    run = {"target_id": "T1", "claim_id": "C2", "reported": "-0.09", "match": True, "aligned": True, "pointer_verified": True,
           "tier": 1, "alignment_issues": [], "detail": "", "definition_fit": {"status": "several", "fitting": ["a", "b"]}}
    v = claim_verdict(claim, {"runs": [run], "checks": [], "plan": {}})
    assert v["verdict"] == "verified" and v["confidence"] == "Low" and "several definitions" in " ".join(v["reasons"])


def _plots(tmp_path):
    f = tmp_path / "paper"
    (f / "data").mkdir(parents=True)
    pd.DataFrame({"plot_id": [f"P{i}" for i in range(60)], "site": ["A", "B", "C"] * 20,
                  "yield": [5.0, 4.0, 3.0] * 20}).to_csv(f / "data" / "plots.csv", index=False)
    return f


def test_comparison_run_uses_the_population_check(tmp_path):
    f = _plots(tmp_path)
    comp = dict(COMP, files=["data/plots.csv"], quote="A had the highest yield, followed by B and C (n = 600 plots)")
    res = {"comparison_id": "D1", "values": {"A": 5.0, "B": 4.0, "C": 3.0}, "file": "data/plots.csv", "table": None,
           "columns": ["plot_id", "site", "yield"], "filter": "all plots", "n_used": 600, "aligned": True, "note": ""}
    run = comparison_runs([comp], [res], f, {"inventory": []}, {"data/plots.csv"}, {})[0]
    assert run["status"] == HOLDS and run["aligned"] is False          # 60 plots in the file, the script claimed 600
    assert any("not counted from the data" in i for i in run["alignment_issues"])
    ok = comparison_runs([comp], [dict(res, n_used=60)], f, {"inventory": []}, {"data/plots.csv"}, {})[0]
    assert ok["aligned"] is True


def test_reversal_on_the_same_single_file_stays_unconfirmed(tmp_path, monkeypatch):
    f = _plots(tmp_path)
    comp = dict(COMP, files=["data/plots.csv"])
    first = {"comparison_id": "D1", "values": {"A": 3.0, "B": 4.0, "C": 5.0}, "file": "data/plots.csv", "table": None,
             "columns": ["plot_id", "site", "yield"], "filter": "", "n_used": 60, "aligned": True, "note": ""}
    run = comparison_runs([comp], [first], f, {"inventory": []}, {"data/plots.csv"}, {})[0]
    assert run["status"] == REVERSED and run["aligned"]

    async def fake_call(*a, **k):
        return ScriptOut(reasoning="", code="pass")
    monkeypatch.setattr(reproduce, "call_json", fake_call)
    monkeypatch.setattr(reproduce, "_profiles", lambda *a, **k: "")
    monkeypatch.setattr(reproduce, "run_script", lambda *a, **k: ("RESULT_JSON=" + json.dumps([dict(first, method="again")]), "", 0))
    S = {"comparison_runs": [run], "comparisons": [comp], "repro_log": []}
    ing = {"inventory": [{"path": "data/plots.csv", "kind": "data"}]}
    asyncio.run(reproduce._confirm_reversals(S, ing, f, None, ledger=None))
    assert run["aligned"] is False and "not independent" in run["alignment_issues"][-1] and "confirmed_by" not in run


def test_minus_and_plus_minus_drawn_by_a_symbol_font_are_recognised():
    import pymupdf
    from auditor.glyphs import _bitmap, classify_shape
    symb, helv = pymupdf.Font("symb"), pymupdf.Font("helv")
    assert {ch: classify_shape(*_bitmap(symb, ch)) for ch in "−±≤≥"} == {"−": "−", "±": "±", "≤": "≤", "≥": "≥"}
    assert all(classify_shape(*_bitmap(helv, ch)) is None for ch in "0123456789=#%.")


def test_page_text_is_unchanged_without_symbol_fonts(tmp_path):
    import pymupdf
    from auditor.glyphs import page_text, symbol_map
    p = tmp_path / "plain.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((50, 72), "Mean difference -0.22 (95% CI -0.37 to -0.07).", fontsize=10)
    d.save(p)
    d = pymupdf.open(p)
    m = symbol_map(d)
    assert m == {} and page_text(d[0], m) == d[0].get_text()


def test_claim_resting_on_an_unreproduced_test_says_so_when_data_exist():
    claim = _claim("Exposure was associated with lower test scores.")
    plan = {"C1": {"data_files": ["scores.csv"], "inferential_statements": ["Exposure was associated with lower test scores"]}}
    v = claim_verdict(claim, {"runs": [], "checks": [], "plan": plan})
    assert v["verdict"] == "cannot" and "statistical test or model" in v["reasons"][0]
