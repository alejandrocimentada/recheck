"""General fixes found by running Recheck on papers from other fields (ecology, meta-research). Synthetic data only."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from auditor.ingest import is_excluded_doc, profile_data_file  # noqa: E402
from auditor.numguard import paper_finder, table_windows  # noqa: E402
from auditor.reproduce import load_table, unreadable_files  # noqa: E402

TABLE_PAGE = ("Table 3. Model results for each group, with parameter likelihoods and estimates.\nGroup\nResponse\n"
              "Parameter likelihood\nEstimate\nGroup A\nIntercept\n1.000\n9.06\nTreatment\n0.245\n0.778\nAge\n0.227\n"
              "0.077\n" + "\n".join(f"row {i}\n{i}.5" for i in range(60)))


def test_number_in_a_pdf_table_is_found_with_its_row_labels():
    ing = {"docs": [{"doc": "paper.pdf", "pages": [{"page": 10, "text": TABLE_PAGE}]}]}
    f = paper_finder(ing)
    hit = f(0.778, "The treatment parameter had a likelihood of 0.778 in group A.")
    assert hit and hit["page"] == 10 and "0.778" in hit["quote"] and "likelihood" in hit["quote"]
    assert f(0.912, "The treatment parameter had a likelihood of 0.912.") is None


def test_table_windows_keep_the_number_line_and_stay_short():
    ws = table_windows(TABLE_PAGE)
    assert all(len(w) <= 500 for w in ws)
    assert any(w.endswith("0.778") and "Treatment" in w for w in ws)


def _pdf(path: Path, text: str):
    import pymupdf
    d = pymupdf.open()
    d.new_page().insert_text((50, 72), text, fontsize=10)
    d.save(path)


def test_reference_list_citing_an_erratum_is_not_excluded(tmp_path):
    p = tmp_path / "S1_Index.pdf"
    _pdf(p, "A1.\nErratum. Journal of examples. 2001;5(3):134. PubMed PMID:\n11239814.\nA2. Another article. 2004;2:10.")
    assert is_excluded_doc("supplementary/S1_Index.pdf", p) is None


def test_a_document_headed_erratum_is_still_excluded(tmp_path):
    p = tmp_path / "notice.pdf"
    _pdf(p, "Erratum\nIn the article by Doe et al., the second table contained an error.")
    assert is_excluded_doc("notice.pdf", p)


def test_stata_file_is_profiled_and_loaded(tmp_path):
    df = pd.DataFrame({"respondent_id": range(1, 31), "score": [x % 7 for x in range(30)]})
    p = tmp_path / "survey.dta"
    df.to_stata(p, write_index=False)
    prof = profile_data_file(p)
    assert not prof.get("error") and not prof.get("unreadable")
    assert prof["tables"][0]["n_rows"] == 30 and "respondent_id" in prof["tables"][0]["columns"]
    assert len(load_table(p, None)) == 30


def test_truncated_file_is_reported_unreadable_and_its_values_are_not_comparable(tmp_path):
    df = pd.DataFrame({"respondent_id": range(1, 3001), "score": [x % 7 for x in range(3000)]})
    p = tmp_path / "survey.dta"
    df.to_stata(p, write_index=False)
    p.write_bytes(p.read_bytes()[:2000])                 # cut short, as a broken download would be
    prof = profile_data_file(p)
    assert prof.get("error")
    ing = {"inventory": [{"path": "data/survey.dta", "profile": prof}, {"path": "data/ok.csv", "profile": {"tables": []}}]}
    assert list(unreadable_files(ing)) == ["data/survey.dta"]


def test_printed_percentage_is_not_matched_by_a_percentage_read_as_a_fraction():
    from auditor.reproduce import compare
    assert compare("0%", 5.263)["match"] is False          # 5.263 / 100 = 0.05 would round to 0: not a valid reading
    assert compare("12%", 0.12)["match"] is True           # a fraction for a printed percentage
    assert compare("150%", 1.5)["match"] is True
    assert compare("0.12", 12.0)["match"] is True          # a percentage for a printed fraction


def test_not_comparable_runs_are_not_listed_as_matches_and_the_reason_says_why():
    from auditor.verdict import claim_verdict
    claim = {"id": "C1", "text": "Share was 40%.", "quote": "share was 40%", "importance": "core"}
    run = {"target_id": "T1", "claim_id": "C1", "reported": "40%", "computed": 0.4, "match": True, "aligned": False,
           "pointer_verified": True, "tier": 1, "alignment_issues": ["file could not be read in full (it may be truncated or damaged); cause not determined"]}
    v = claim_verdict(claim, {"runs": [run], "checks": [], "plan": {}})
    assert v["label"] == "Cannot be assessed"
    assert "none is comparable" in " ".join(v["reasons"]) and "could not be read in full" in " ".join(v["reasons"])


def test_unreadable_file_wording_is_neutral():
    from auditor import dossier
    assert dossier.UNREADABLE_TEXT == "File could not be read in full (it may be truncated or damaged); cause not determined"
    src = Path(dossier.__file__).read_text(encoding="utf-8")
    assert "author issue" not in src and "system error" not in src


def test_small_summary_table_is_shown_in_full_so_every_row_label_is_visible(tmp_path):
    p = tmp_path / "models.csv"
    pd.DataFrame({"model": ["age and sex", "plus family history", "full clinical"],
                  "c_without": [0.66, 0.68, 0.90], "c_with": [0.68, 0.69, 0.90]}).to_csv(p, index=False)
    rows = profile_data_file(p)["tables"][0]["sample_rows"]
    assert len(rows) == 3 and rows[2][0] == "full clinical"
    big = tmp_path / "big.csv"
    pd.DataFrame({"id": range(100), "x": range(100)}).to_csv(big, index=False)
    assert len(profile_data_file(big)["tables"][0]["sample_rows"]) == 3


def test_rule_text_names_a_serious_flaw_when_nothing_could_be_assessed():
    from auditor.verdict import recommend
    S = {"claims": [{"id": "C1", "importance": "core"}], "problems": [], "failures": [],
         "verdicts": [{"claim_id": "C1", "verdict": "cannot", "tier": 4, "inference_overall": "serious_flaw"}]}
    r = recommend(S)
    assert r["recommendation"] == "Major revision" and "serious design flaw" in r["rule"] and "no contradiction" not in r["rule"]
