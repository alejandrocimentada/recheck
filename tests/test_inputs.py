"""Missing input files (report-only): data files the code reads that neither the folder nor the cited repository
provides. Synthetic scripts from several languages and fields; the code is read as text, never run."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor import inputs  # noqa: E402
from auditor.dossier import finalize_text, render_md, build  # noqa: E402


def _folder(tmp_path: Path, files: dict) -> tuple[Path, list[dict]]:
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    inv = [{"path": rel, "kind": "code" if Path(rel).suffix.lower() in inputs.CODE_LANG else "data"} for rel in files]
    return tmp_path, inv


def _missing(tmp_path, files):
    folder, inv = _folder(tmp_path, files)
    return {(x["script"], x["line"], x["file"]) for x in inputs.missing_inputs(folder, inv)}


def test_r_ecology_script(tmp_path):
    files = {"analysis/plots.R": "library(readr)\n# read.csv('old_counts.csv')  commented out\n"
                                 "counts <- read.csv(\"data/pollinator_counts.csv\")\n"
                                 "sites <- readr::read_csv('sites.csv')\n"
                                 "traits <- readRDS(file = \"traits.rds\")\n"
                                 "clim <- read.csv(\"https://example.org/climate.csv\")\n"
                                 "write.csv(summary_tab, \"summary.csv\")\nx <- read.csv('summary.csv')\n",
             "data/sites.csv": "a\n1\n"}
    assert _missing(tmp_path, files) == {("analysis/plots.R", 3, "data/pollinator_counts.csv"),
                                         ("analysis/plots.R", 5, "traits.rds")}


def test_python_genomics_script(tmp_path):
    files = {"src/de.py": "import pandas as pd\nimport numpy as np\n"
                          "expr = pd.read_csv('counts_matrix.tsv.gz', sep='\\t')\n"
                          "meta = pd.read_excel(\"samples.xlsx\")  # sample sheet\n"
                          "emb = np.load('embedding.npy')\n"
                          "with open('genes.txt') as f:\n    genes = f.read()\n"
                          "with open('results.csv', 'w') as f:\n    f.write('x')\n"
                          "res = pd.read_csv('results.csv')\n",
             "samples.xlsx": "x"}
    assert _missing(tmp_path, files) == {("src/de.py", 3, "counts_matrix.tsv.gz"), ("src/de.py", 5, "embedding.npy"),
                                         ("src/de.py", 6, "genes.txt")}


def test_stata_economics_do_file(tmp_path):
    files = {"do/main.do": "* use \"old.dta\"\nuse \"panel_2010_2020.dta\", clear\n"
                           "merge 1:1 id using county_controls\nsave \"merged.dta\", replace\nuse merged, clear\n"
                           "import delimited using \"wages.csv\", clear\n",
             "wages.csv": "a\n"}
    assert _missing(tmp_path, files) == {("do/main.do", 2, "panel_2010_2020.dta"),
                                         ("do/main.do", 3, "county_controls.dta")}


def test_matlab_neuroscience_and_julia(tmp_path):
    files = {"spikes.m": "% load('old.mat')\nload spikes_session1.mat\nT = readtable('trials.csv');\n",
             "fit.jl": "using CSV, DataFrames\ndf = CSV.read(\"behaviour.csv\", DataFrame)\n",
             "trials.csv": "a\n"}
    assert _missing(tmp_path, files) == {("spikes.m", 2, "spikes_session1.mat"), ("fit.jl", 2, "behaviour.csv")}


def test_rmarkdown_reads_only_inside_chunks_and_notebook_cells(tmp_path):
    rmd = ("---\ntitle: x\n---\nWe used read.csv(\"prose_only.csv\") in the text.\n\n```{r}\n"
           "d <- read.csv(\"survey_wave2.csv\")\n```\n")
    nb = {"cells": [{"cell_type": "markdown", "source": ["pd.read_csv('in_markdown.csv')"]},
                    {"cell_type": "code", "source": ["import pandas as pd\n", "df = pd.read_parquet('cohort.parquet')\n"]}]}
    files = {"report.Rmd": rmd, "nb/analysis.ipynb": json.dumps(nb)}
    folder, inv = _folder(tmp_path, files)
    found = inputs.missing_inputs(folder, inv)
    assert {(x["script"], x["where"], x["file"]) for x in found} == {
        ("report.Rmd", "line 7", "survey_wave2.csv"), ("nb/analysis.ipynb", "cell 2, line 2", "cohort.parquet")}


def test_file_present_under_another_folder_or_compressed_counts_as_present(tmp_path):
    files = {"run.R": "a <- read.csv('input/a.csv')\nb <- read.csv('b.csv')\n",
             "raw/a.csv": "x\n", "b.csv.gz": "x"}
    assert _missing(tmp_path, files) == set()


def test_downloaded_script_cited_with_its_source_url_and_question(tmp_path):
    folder, inv = _folder(tmp_path, {"_recheck_fetched/osf_x/High_Quality.Rmd": "```{r}\nd <- read.csv(\"d_main.csv\")\n```\n",
                                     "_recheck_fetched/osf_x/Part2.Rmd": "```{r}\nd <- read.csv(\"d_main.csv\")\n```\n"})
    for e in inv:
        e["source_url"] = "https://osf.io/download/abcde/"
    S = {"ing": {"folder": str(folder), "inventory": inv}}
    probs = inputs.missing_input_problems(S)
    assert len(probs) == 1                                   # one gap per missing file, every script cited
    p = probs[0]
    assert p["type"] == "missing_input" and p["file"] == "d_main.csv" and p["line"] == 2
    assert p["doc"].endswith("High_Quality.Rmd") and p["source_url"] == "https://osf.io/download/abcde/"
    assert p["extra_citations"][0]["doc"].endswith("Part2.Rmd")
    q = inputs.missing_input_questions(probs)
    assert len(q) == 1 and "d_main.csv" in q[0]["question"] and q[0]["citation"]["line"] == 2


def test_code_is_never_run(tmp_path, monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("code must not be run"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("code must not be run"))
    _missing(tmp_path, {"x.py": "import os\nos.system('rm -rf /')\nd = open('in.dat').read()\n"})


# ---------------------------------------------------------------- report-only: verdicts and recommendation unchanged

def _paper_state(tmp_path, with_code: bool) -> dict:
    files = {"paper.pdf": "x", "data/survey.csv": "a\n1\n"}
    if with_code:
        files["code/analysis.R"] = "d <- read.csv('d_main.csv')\nraw <- read.csv('data/survey.csv')\n"
    folder, inv = _folder(tmp_path, files)
    claim = {"id": "C1", "text": "MTurk recall was lower.", "quote": "MTurk participants recalled less.", "doc": "paper.pdf",
             "page": 3, "section": "Results", "conditions": "", "importance": "core"}
    v = {"claim_id": "C1", "verdict": "verified", "label": "Verified", "tier": 2, "tier_label": "Data recomputed",
         "confidence": "High", "checked": "1 of 1", "reasons": ["recomputed"], "inference_overall": "justified",
         "data_integrity": [], "check_ids": [], "run_ids": [], "comparison_ids": []}
    return {"paper_id": "p", "claims": [claim], "verdicts": [v], "runs": [], "checks": [], "inference": {},
            "plan": {"C1": {"data_files": ["data/survey.csv"]}}, "failures": [], "questions": [],
            "ing": {"folder": str(folder), "inventory": inv, "excluded": []}}


def test_missing_input_never_changes_verdict_or_recommendation(tmp_path):
    from auditor import verdict
    S0 = _paper_state(tmp_path / "a", with_code=False)
    S1 = _paper_state(tmp_path / "b", with_code=True)
    for S in (S0, S1):
        S["verdicts_in"] = [dict(v) for v in S["verdicts"]]
        S["problems"] = verdict.problems(S)
        S["recommendation"] = verdict.recommend(S)
        from auditor.inputs import missing_input_problems
        S["problems"] += missing_input_problems(S)      # as decide() does: after the recommendation
    assert S0["recommendation"] == S1["recommendation"] and S1["recommendation"]["recommendation"] == "Accept"
    assert [p["type"] for p in S1["problems"]] == ["missing_input"] and S0["problems"] == []
    finalize_text(S1)
    assert "d_main.csv" in S1["questions"][-1]["question"]
    dj, md = build(S1, {})
    assert dj["recommendation"] == S0["recommendation"]
    assert [e["verdict"] for e in dj["evidence_check"]] == ["verified"]
    assert "`code/analysis.R` line 1 \"d <- read.csv('d_main.csv')\"" in md
