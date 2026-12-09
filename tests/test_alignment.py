"""Root causes of a false Contradicted: a denominator copied from the paper onto a partial file, a confirmation that
re-runs the same partial file, and two data files that disagree. Synthetic data only."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from auditor import reproduce  # noqa: E402
from auditor.reproduce import alignment_guard, independence, units_in_file  # noqa: E402
from auditor.schemas import ScriptOut  # noqa: E402
from auditor.verdict import claim_verdict, problems  # noqa: E402

TARGET = {"target_id": "T1", "claim_id": "C1", "description": "Share of patients with a variant in gene G, of the 105 patients",
          "reported_value": "12%", "quote": "variants in gene G in 12% of patients", "files": ["partial.csv", "summary.csv"]}


def _folder(tmp_path):
    # partial.csv: long format, only 23 distinct samples (a subset), 4 of them with the variant
    rows = ["Gene,Type,Sample"] + [f"G{i % 5},Mut,S{i % 23:02d}" for i in range(80)] + [f"GENE_G,Mut,S{i:02d}" for i in range(4)]
    (tmp_path / "partial.csv").write_text("\n".join(rows), encoding="utf-8")
    # summary.csv: one row per gene with counts; 'tumor_count' is a count column, not a unit identifier
    (tmp_path / "summary.csv").write_text("gene,point_mutation_tumor_count,point_mutation_pct\nGENE_G,12,11\nOTHER,5,5\n",
                                          encoding="utf-8")
    return tmp_path


def test_units_counted_by_code_and_count_columns_ignored(tmp_path):
    f = _folder(tmp_path)
    u = units_in_file(f, "partial.csv", None, ["Gene", "Type", "Sample"])
    assert u == {"n": 23, "column": "Sample", "file": "partial.csv", "table": None, "approximate": False, "nested_in": []}
    s = units_in_file(f, "summary.csv", None, ["gene", "point_mutation_tumor_count"])
    assert s["approximate"] and s["summary_table"]          # one row per gene with counts: not a population


def test_unit_id_columns_from_other_fields():
    """Identifier columns as named in clinical, omics, single-cell, survey, ecology and lab datasets."""
    from auditor.reproduce import is_unit_id_column
    ok = ["SubjectID", "subject_id", "USUBJID", "participant_id", "ParticipantID", "donor_id", "case_id", "CaseNo",
          "specimen_id", "Specimen ID", "cell_barcode", "CellBarcode", "barcode", "barcodes", "eid", "SEQN", "IID",
          "FID", "mrn", "PTID", "respondent_id", "hhid", "student_id", "mouse_id", "Animal ID", "plant_no",
          "tree_id", "isolate_name", "strain", "embryo_id", "organoid_id", "biopsy_id", "uuid", "accession",
          "Sample_Name", "patientID", "nucleus_id", "family_id", "school_code"]
    bad = ["age", "sex", "BMI", "cell_type", "celltype", "n_cells", "case_control", "donor_age", "sample_type",
           "Sample source", "subject_group", "treatment", "dose_mg", "visit_date", "strain_background",
           "plot_area", "mean_expression", "n_samples", "Number of patients", "% mutated", "count"]
    for c in ok:
        assert is_unit_id_column(c), c
    for c in bad:
        assert not is_unit_id_column(c), c


def test_no_unit_column_falls_back_to_rows_marked_approximate(tmp_path):
    rows = ["age,sex,score"] + [f"{30 + i},{'MF'[i % 2]},{i}" for i in range(40)]
    (tmp_path / "wide.csv").write_text(chr(10).join(rows), encoding="utf-8")
    u = units_in_file(tmp_path, "wide.csv", None, ["score"])
    assert u["approximate"] and not u["summary_table"] and u["n"] == 40 and u["column"] is None
    issues = alignment_guard({"aligned": True, "n_used": 105, "note": ""}, TARGET, u)
    assert any("approximate: no unit-ID column found" in x for x in issues)
    # a table whose ID column was not among the script's columns is still found
    (tmp_path / "ids.csv").write_text(chr(10).join(["participant_id,score"] + [f"P{i},{i}" for i in range(105)]), encoding="utf-8")
    u2 = units_in_file(tmp_path, "ids.csv", None, ["score"])
    assert u2 == {"n": 105, "column": "participant_id", "file": "ids.csv", "table": None, "approximate": False, "nested_in": []}


def test_summary_table_check_not_applied(tmp_path):
    (tmp_path / "groups.csv").write_text("group,n_patients,pct_responders" + chr(10) + "A,60,40" + chr(10) + "B,45,20", encoding="utf-8")
    u = units_in_file(tmp_path, "groups.csv", None, ["n_patients", "pct_responders"])
    assert u["summary_table"]
    assert alignment_guard({"aligned": True, "n_used": 105, "note": ""}, TARGET, u) == []


def test_aggregated_tables_without_count_words_are_summaries(tmp_path):
    """Per-group tables whose count columns are named with plural unit words (epidemiology, ecology, single-cell)."""
    nl = chr(10)
    tables = {
        "risk.csv": ["score_min,score_max,participants_at_risk,incident_diabetes_cases", "0,10,605,30", "11,20,1562,120", "21,30,267,40"],
        "sites.csv": ["site,Trees,seedlings", "A,120,300", "B,98,250"],
        "clusters.csv": ["cluster,Cells,donors", "Ex1,5012,48", "Ex2,4410,47"],
    }
    for name, rows in tables.items():
        (tmp_path / name).write_text(nl.join(rows), encoding="utf-8")
        u = units_in_file(tmp_path, name, None, rows[0].split(","))
        assert u["approximate"] and u["summary_table"], name
        assert alignment_guard({"aligned": True, "n_used": 105, "note": ""}, TARGET, u) == [], name
    # one row per person with a singular unit word in a value column is NOT a summary table
    (tmp_path / "people.csv").write_text(nl.join(["patient age,score"] + [f"{40 + i},{i}" for i in range(30)]), encoding="utf-8")
    u = units_in_file(tmp_path, "people.csv", None, ["score"])
    assert u["approximate"] and not u["summary_table"] and u["n"] == 30


def test_bare_unit_column_with_few_values_is_a_group(tmp_path):
    rows = ["Case,score"] + [f"{'yes' if i % 3 else 'no'},{i}" for i in range(50)]
    (tmp_path / "cc.csv").write_text(chr(10).join(rows), encoding="utf-8")
    u = units_in_file(tmp_path, "cc.csv", None, ["Case", "score"])
    assert u["approximate"]                       # 'Case' with 2 values is not an ID column


def test_unit_id_columns_by_name():
    from auditor.reproduce import is_unit_id_column
    for ok in ("Sample", "Sample ID #", "Patient_ID", "subject id", "ID", "donor", "Case No."):
        assert is_unit_id_column(ok), ok
    for bad in ("Tumor type", "point_mutation_tumor_count", "case_status", "Gene", "Mutant samples (%)",
                "CancerSEEK Test Result", "patient age"):
        assert not is_unit_id_column(bad), bad


def test_denominator_copied_from_paper_onto_partial_file_is_not_comparable(tmp_path):
    f = _folder(tmp_path)
    run = {"aligned": True, "n_used": 105, "note": "", "computed": 3.8}
    issues = alignment_guard(run, TARGET, units_in_file(f, "partial.csv", None, "['Gene', 'Type', 'Sample']"))
    assert any("not counted from the data" in x for x in issues)
    assert any("population smaller than the paper's" in x for x in issues)
    # the paper's own population present in the file: no issue
    assert alignment_guard(run, TARGET, {"n": 105, "column": "Sample", "file": "x", "table": None}) == []


def test_confirmation_on_same_partial_file_is_not_independent(tmp_path):
    f = _folder(tmp_path)
    files = {"partial.csv", "summary.csv"}
    first = {"file": "partial.csv", "table": None, "columns": ["Gene", "Sample"]}
    same = {"file": "partial.csv", "table": None, "columns": ["Gene", "Sample"], "n_used": 23}
    assert independence(first, same, f, TARGET, files)                  # refused (partial population, same method)
    whole = {"file": "summary.csv", "table": None, "columns": ["gene", "point_mutation_tumor_count"]}
    assert "same file, table and columns" in independence(whole, dict(whole, n_used=105), f, TARGET, files)
    partial = {"file": "partial.csv", "table": None, "columns": ["Gene", "Type", "Sample"], "n_used": 105}
    assert "not counted from the data" in independence(first, partial, f, TARGET, files)
    other = {"file": "summary.csv", "table": None, "columns": ["gene", "point_mutation_tumor_count"], "n_used": 105}
    assert independence(first, other, f, TARGET, files) is None
    assert "did not name a file" in independence(first, {"computed": 1}, f, TARGET, files)


def _confirm(tmp_path, monkeypatch, result):
    f = _folder(tmp_path)

    async def fake_call(*a, **k):
        return ScriptOut(reasoning="", code="pass")
    monkeypatch.setattr(reproduce, "call_json", fake_call)
    monkeypatch.setattr(reproduce, "run_script", lambda *a, **k: ("RESULT_JSON=" + json.dumps([result]), "", 0))
    run = {"target_id": "T1", "claim_id": "C1", "description": TARGET["description"], "reported": "12%",
           "reported_quote": TARGET["quote"], "doc": "paper.pdf", "page": 1, "computed": 9.0, "file": "partial.csv",
           "table": None, "columns": ["Gene", "Sample"], "filter": "", "n_used": 23, "note": "", "match": False,
           "aligned": True, "pointer_verified": True, "alignment_issues": [], "detail": "computed 9 vs reported 12%", "tier": 1}
    S = {"runs": [run], "repro_log": []}
    ing = {"inventory": [{"path": "partial.csv", "kind": "data"}, {"path": "summary.csv", "kind": "data"}],
           "docs": []}
    monkeypatch.setattr(reproduce, "_profiles", lambda *a, **k: "")
    asyncio.run(reproduce._confirm_mismatches(S, ing, f, None, {"T1": TARGET}, ledger=None))
    return S, run


def test_two_files_disagree_is_a_finding_and_cannot(tmp_path, monkeypatch):
    S, run = _confirm(tmp_path, monkeypatch, {
        "target_id": "T1", "computed": 11.4, "n_used": 105, "file": "summary.csv", "table": None,
        "columns": ["gene", "point_mutation_tumor_count"], "reported_value_reproducible": True, "note": ""})
    assert run["files_inconsistent"]["file_b"] == "summary.csv" and run["aligned"] is False
    claim = {"id": "C1", "importance": "core", "text": "x", "quote": "variants in gene G in 12% of patients", "needs": ["data"]}
    S.update(claims=[claim], plan={}, checks=[], inference={}, figures={})
    v = claim_verdict(claim, S)
    assert v["verdict"] == "cannot" and "disagree" in v["reasons"][0]
    gaps = [p for p in problems(S) if p["type"] == "data_inconsistency"]
    assert gaps and gaps[0]["text"].startswith("[C1] data files inconsistent: ")
    assert "partial.csv gives 9" in gaps[0]["text"] and "summary.csv gives 11.4" in gaps[0]["text"]


def test_same_file_confirmation_does_not_confirm_a_mismatch(tmp_path, monkeypatch):
    S, run = _confirm(tmp_path, monkeypatch, {
        "target_id": "T1", "computed": 9.0, "n_used": 23, "file": "partial.csv", "table": None,
        "columns": ["Gene", "Sample"], "reported_value_reproducible": False, "note": ""})
    assert "confirmed_by" not in run and run["aligned"] is False
    assert "not independent" in run["alignment_issues"][-1]


def test_ids_numbered_within_each_site_are_counted_per_site(tmp_path):
    import pandas as pd
    f = tmp_path / "survey"
    f.mkdir()
    rows = [{"site": s, "respondent_id": i, "visit": v, "score": i % 5}
            for s in ("north", "south", "east") for i in range(1, 41) for v in (1, 2)]
    pd.DataFrame(rows).to_csv(f / "s.csv", index=False)
    u = units_in_file(f, "s.csv", None, ["respondent_id", "score"])
    assert u["n"] == 120 and u["nested_in"] == ["site"]     # 40 per site; the visit column is not a nesting level
    target = {"description": "mean score of the 120 participants", "quote": "", "reported_value": "2.0"}
    assert not alignment_guard({"aligned": True, "n_used": 120, "note": ""}, target, u)
    assert alignment_guard({"aligned": True, "n_used": 240, "note": ""}, target, u)   # visits are not units
