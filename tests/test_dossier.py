"""Dossier text rules: number guard (issue 3), missing information from the same records (issue 4), full profiles."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor.dossier import guard_model_text, missing_info  # noqa: E402
from auditor.numguard import untraced, pool  # noqa: E402
from auditor.reproduce import _profiles  # noqa: E402

Q_WEIGHT = "After weighting by national incidence, we estimate the sensitivity of the assay at 55% across all tumor types."


PAPER = {"docs": [{"doc": "paper.pdf", "pages": [
    {"page": 2, "text": "The me- dian age of patients at diagnosis was 64 (range 22 to 93). Our control group included 812 "
                        "volunteers with a median age of 55 (range 17 to 88)."},
    {"page": 9, "text": "References 62. Smith J, Nature 39, 1-10."}]}]}


def _S():
    return {"ing": PAPER,
        "claims": [{"id": "C1", "quote": "The assay was positive in a median of 70% of the tumor types studied.", "text": "x"}],
        "inference": {"C1": {"points": [{"item": "effect_size_vs_significance", "quote": Q_WEIGHT,
                                         "explanation": "Median of 70% hides a range down to 33% and a 62% overall mean. "
                                                        "Incidence-weighted sensitivity is 55%."}]}},
        "runs": [{"claim_id": "C1", "computed": 70.4659, "reported": "70%", "reported_quote": "median sensitivity was 70%"}],
        "checks": [],
        "questions": [{"question": "Why is localization 39% for lung? What is the 95% CI of the 70% median?", "claim_id": "C1"}],
        "summary_draft": "The test was positive in a median of 70% of cancers. Specificity was 99.9% in controls.",
    }


def test_number_guard_removes_untraced_sentences():
    S = _S()
    guard_model_text(S)
    expl = S["inference"]["C1"]["points"][0]["explanation"]
    assert "62%" not in expl and "33%" not in expl and "55%" in expl
    assert "39%" not in S["questions"][0]["question"] and "95% CI of the 70% median" in S["questions"][0]["question"]
    assert "99.9" not in S["summary_draft"] and "70%" in S["summary_draft"]
    assert len(S["number_guard_removed"]) == 3     # 62/33 (a reference '62.' does not count: no shared word), 39%, 99.9


def test_number_guard_keeps_true_number_with_extra_citation():
    # Issue: 'median 64' is on p.2 but not in the concern's own quote: keep it and cite p.2
    S = _S()
    S["inference"]["C1"]["points"][0].update(
        item="confounding", quote="Our control group included 812 volunteers with a median age of 55",
        explanation="Controls were younger (median 55) than patients (median 64); no adjustment for age is described.")
    guard_model_text(S)
    p = S["inference"]["C1"]["points"][0]
    assert "median 64" in p["explanation"]
    assert p["extra_citations"][0]["page"] == 2 and "dian age of patients at diagnosis was 64" in p["extra_citations"][0]["quote"]


def test_number_guard_accepts_computed_and_rounded():
    allowed = pool("reported 82%", computed=[81.739])
    assert untraced("We computed 81.7% against the reported 82%.", allowed) == []
    assert untraced("Stage II and Fig. 3 and Table S8 are labels.", set()) == []


def test_missing_info_consistent_with_records():
    S = {"claims": [{"id": c, "text": f"claim {c}"} for c in ("C4", "C5", "C6")],
         "verdicts": [{"claim_id": c, "verdict": "cannot", "run_ids": []} for c in ("C4", "C5", "C6")],
         "plan": {"C4": {"data_files": ["data/x.xlsx"]}, "C5": {"data_files": []}, "C6": {"figure_only": True, "data_files": []}},
         "runs": [{"claim_id": "C5", "target_id": "T7", "computed": 81.7, "match": True}],
         "ing": {"inventory": [{"kind": "data", "path": "data/x.xlsx"}]}}
    out = " ".join(missing_info(S))
    assert "C4" not in out and "C5" not in out          # data exists / a value was recomputed: never "no data"
    assert "C6: supported only by a figure" in out


def test_profiles_keep_every_sheet():
    tables = [{"name": f"Table S{i}", "n_rows": 10, "n_cols": 30, "columns": [f"column number {j} with a long name" for j in range(30)],
               "sample_rows": [["v" * 40] * 30] * 3} for i in range(1, 12)]
    ing = {"inventory": [{"path": "d.xlsx", "profile": {"tables": tables}}]}
    s = _profiles(ing, {"d.xlsx"})
    assert all(f"Table S{i}\"" in s for i in range(1, 12))


def test_fully_scrubbed_concern_is_dropped():
    from auditor.verdict import problems
    S = _S()
    S["inference"]["C1"]["points"][0].update(status="concern", quote_verified=True, doc="p.pdf", page=4,
                                              explanation="Median of 70% hides a 62% overall mean.")
    guard_model_text(S)
    assert S["inference"]["C1"]["points"][0]["explanation"] == ""
    S["runs"] = []
    assert problems(S) == []


def test_finder_percent_fallback_but_not_bare_integers():
    from auditor.numguard import paper_finder
    ing = {"docs": [{"doc": "paper.pdf", "pages": [
        {"page": 3, "text": "The red point indicates the test's average performance (62%) at high specificity."},
        {"page": 9, "text": "See reference 62 for the full protocol of the assay used here."}]}]}
    f = paper_finder(ing)
    hit = f(62, "The pooled sensitivity is 62%.")
    assert hit and hit["page"] == 3 and "(62%)" in hit["quote"]
    assert f(62, "The cohort enrolled 62 sites.") is None          # bare integer: content word still required
    assert f(48, "The pooled sensitivity is 48%.") is None          # not in the paper: removed


# ---------------------------------------------------------------- shorter markdown, complete dossier.json

LONG_Q = ("Participants on MTurk were less attentive than participants on the other platforms, and this pattern held for "
          "every attention check, every memory question and every open-ended answer that we coded in the main study, "
          "which is why we recommend against MTurk for survey research in psychology and related fields.")


def _trim_state(tmp_path):
    from auditor.verdict import problems
    (tmp_path / "paper.pdf").write_text("x")
    claims = [{"id": f"C{i}", "text": f"claim {i}", "quote": f"quote {i}", "doc": "paper.pdf", "page": i, "section": "R",
               "conditions": "", "importance": "core"} for i in range(1, 6)]
    vs = [{"claim_id": c["id"], "verdict": "cannot", "label": "Cannot be assessed", "tier": 4, "tier_label": "Text only",
           "confidence": "Low", "checked": "nothing", "reasons": ["no data"], "inference_overall": "overreach",
           "data_integrity": [], "check_ids": [], "run_ids": [], "comparison_ids": []} for c in claims]
    point = {"item": "overreach", "status": "concern", "quote_verified": True, "quote": LONG_Q, "doc": "paper.pdf",
             "page": 9, "explanation": "The recommendation generalises beyond the five platforms and one survey studied. "
                                       "It also ignores cost differences that the paper itself reports."}
    S = {"paper_id": "p", "claims": claims, "verdicts": vs, "runs": [], "checks": [], "failures": [], "questions": [],
         "inference": {"C1": {"points": [dict(point)]}, "C2": {"points": [dict(point)]}},
         "plan": {c["id"]: {"data_files": []} for c in claims}, "summary_draft": "s",
         "ing": {"folder": str(tmp_path), "inventory": [{"path": "paper.pdf", "kind": "document"}], "excluded": []}}
    S["plan"]["C4"] = {"figure_only": True, "data_files": []}
    S["problems"] = problems(S)
    S["recommendation"] = {"recommendation": "Minor revision", "confidence": "Low", "rule": "r"}
    return S


def test_concern_once_in_5a_with_full_quote_and_pointers_in_section_3(tmp_path):
    from auditor.dossier import build
    dj, md = build(_trim_state(tmp_path), {})
    sec3, sec5 = md.split("## 3.")[1].split("## 4.")[0], md.split("### 5a.")[1].split("### 5b.")[0]
    assert md.count(LONG_Q) == 1 and LONG_Q in sec5               # full quote, once, in 5a
    assert "**Concern, overreach** (C1, C2) [P1]: The recommendation generalises" in sec5
    assert "It also ignores cost" not in md                       # one sentence per concern in the Markdown
    assert sec3.count("[P1]") == 2                       # each affected claim points to it
    assert "**Claim:** `paper.pdf` p.1 \"quote 1\"" in sec3           # verdict, checked, why and quote stay
    # dossier.json keeps everything
    inf = [c for e in dj["evidence_check"] for c in e["citations"] if c["type"] == "inference"]
    assert len(inf) == 2 and all(c["quote"] == LONG_Q and "It also ignores cost" in c["detail"] for c in inf)
    assert all(c["problem_ref"] == "P1" for c in inf)


def test_missing_information_grouped_by_kind(tmp_path):
    from auditor.dossier import build
    dj, md = build(_trim_state(tmp_path), {})
    sec5b = md.split("### 5b.")[1].split("## 6.")[0]
    assert "No data or code in the folder that tests C1-C3, C5." in sec5b
    assert "Supported only by a figure; the underlying values are not in the folder: C4." in sec5b
    assert "claim 1" not in sec5b                                  # claim text is in section 2, not repeated
    assert len([m for m in dj["missing_information"] if m.startswith("C")]) == 5   # json keeps one line per claim



def test_concise_selection_by_rules(tmp_path):
    """5a: data problems found by code first, then serious flags, then overreach on core claims, then the rest;
    at most 10 shown, the others counted. Section 3: at most 2 concerns per claim, highest priority first."""
    from auditor.dossier import build
    S = _trim_state(tmp_path)
    S["claims"][4]["importance"] = "secondary"
    pts = []
    for i, item in enumerate(["confounding", "multiple_comparisons", "design_population", "independent_validation",
                              "effect_size_vs_significance", "sample_independence", "confounding", "design_population"]):
        pts.append({"item": item, "status": "concern", "quote_verified": True, "quote": f"passage {i} of the paper",
                    "doc": "paper.pdf", "page": 2, "explanation": f"Minor issue {i}. Second sentence {i}."})
    serious = {"item": "confounding", "status": "serious", "confirmed": False, "quote_verified": True,
               "quote": "a serious passage", "doc": "paper.pdf", "page": 5, "explanation": "Serious issue. More."}
    S["inference"]["C3"] = {"points": pts + [serious]}
    S["inference"]["C5"] = {"points": [{**pts[0], "item": "overreach", "quote": "secondary overreach passage"}]}
    from auditor.verdict import problems
    S["problems"] = problems(S) + [{"type": "missing_input", "severity": "reporting", "file": "d.csv", "claims": [],
                                    "text": "the authors' code reads `d.csv`, which is not in the folder.", "quote": "d <- read.csv('d.csv')",
                                    "doc": "code/a.R", "page": None, "line": 3, "where": "line 3"}]
    dj, md = build(S, {})
    gaps = dj["reporting_gaps"]
    assert [g["priority"] for g in gaps] == sorted(g["priority"] for g in gaps)
    assert gaps[0]["type"] == "missing_input" and gaps[1]["severity"].startswith("concern (serious")
    assert gaps[2]["item"] == "overreach" and gaps[2]["claims"] == ["C1", "C2"]       # overreach on core claims
    assert gaps[-1]["claims"] == ["C5"] or gaps[-1]["priority"] == 4
    sec5 = md.split("### 5a.")[1].split("### 5b.")[0]
    assert sec5.count("] [P") + sec5.count(") [P") == 10 and f"{len(gaps) - 10} more minor concerns in dossier.json." in sec5
    assert "`code/a.R` line 3" in sec5                                                  # citation kept
    c3 = md.split("### C3:")[1].split("### C4:")[0]
    assert c3.count("- **Concern") + c3.count("- **Serious") == 2 and "**Serious concern, possible confounding**" in c3   # serious first
    assert "7 more concerns on this claim are listed in dossier.json." in c3
    assert "Second sentence" not in md
    assert len([c for e in dj["evidence_check"] for c in e["citations"] if c["type"] == "inference"]) == 12  # json complete


def test_no_mid_sentence_truncation():
    from auditor.dossier import _gist, _short, cite
    long1 = ("Sensitivity varies widely across types, from 33% in breast to 98% in ovary, and the incidence-weighted "
             "value of 55% is lower than the median, e.g. for lung it is 59.1% vs. 70%. A second sentence follows.")
    g = _gist(long1)
    assert g.endswith("vs. 70%.") and "..." not in g and "second sentence" not in g       # whole first sentence
    assert _gist("No final period here") == "No final period here."
    d = _short("Median across the eight cancer types of per-type sensitivity (fraction positive, Table S4). Paper "
               "does not state exactly how the median is computed beyond this.")
    assert d == "Median across the eight cancer types of per-type sensitivity" and "..." not in d
    q = ("The first sentence of a long passage runs on for a while to make it long enough to matter here. " * 4).strip()
    c = cite("paper.pdf", 3, q)
    assert c.endswith('matter here. [...]"') and "..." not in c.replace("[...]", "")


def test_plain_words_rounding_summary_and_recommendation(tmp_path):
    from auditor.dossier import _num, _round_text, _summary_text, build
    assert _num(70.46594982) == "70.47" and _num(100.0) == "100" and _num(7) == "7" and _num(0.000312) == "0.00031"
    assert _round_text("computed 70.4659 rounds to reported 70%; p = 0.05") == "computed 70.47 rounds to reported 70%; p = 0.05"
    s = ("The test was positive in 70% of cases. The available text includes the abstract and the first pages. "
         "Specificity was above 99%.")
    assert _summary_text(s) == "The test was positive in 70% of cases. Specificity was above 99%."
    S = _trim_state(tmp_path)
    S["summary"], S["summary_citations"] = s, [{"doc": "paper.pdf", "page": 2, "quote": "q"}]
    dj, md = build(S, {})
    sec1, sec3 = md.split("## 1.")[1].split("## 2.")[0], md.split("## 3.")[1].split("## 4.")[0]
    sec7 = md.split("## 7.")[1]
    assert "Also:" not in sec1 and "first pages" not in sec1
    assert "| Claim | Verdict | Evidence | Key issue |" in sec3 and "| **C1** claim 1 | Cannot be assessed |" in sec3
    assert "nothing in the folder tests it" in sec3 and "worded more strongly than the evidence" in sec3
    assert "(text or figure only; confidence low)" in sec3 and "tier 4" not in sec3
    assert "0 of 5 core claims were verified" in sec7 and "Confidence: low." in sec7
    assert [l for l in md.splitlines() if l.startswith("## ")] == [
        "## 1. Summary", "## 2. Main claims", "## 3. Evidence check", "## 4. Data and code check",
        "## 5. Reporting gaps and missing information", "## 6. Questions for the authors", "## 7. Recommendation"]
    assert dj["summary"] == s and dj["summary_citations"]                     # dossier.json unchanged


def test_no_also_dehyphenated_quotes_and_specific_key_issue(tmp_path):
    from auditor.dossier import _dehyphen, _key_issue, build
    assert _dehyphen("The me- dian age was 64") == "The median age was 64"
    assert _dehyphen("pre- and post-treatment") == "pre- and post-treatment"
    S = _trim_state(tmp_path)
    for q in S.get("questions") or []:
        q["extra_citations"] = [{"doc": "paper.pdf", "page": 2, "quote": "other"}]
    dj, md = build(S, {})
    assert "Also:" not in md
    inf = lambda ref, item, detail, pr=4: {"type": "inference", "item": item, "detail": detail, "problem_ref": ref,
                                           "priority": pr, "status": "concern", "doc": "paper.pdf", "page": 1}
    e = {"claim_id": "C3", "citations": [inf("P1", "overreach", "Worded too strongly."),
                                         inf("P8", "confounding", "Controls were younger than cases (55 vs 64), so age may confound.")]}
    assert _key_issue(e, {}) == "Controls were younger than cases (55 vs 64)"
    only = {"claim_id": "C1", "citations": [inf("P1", "overreach", "Worded too strongly.")]}
    assert _key_issue(only, {}) == "worded more strongly than the evidence"
    used = set()
    a = {"claim_id": "C1", "citations": [inf("P7", "independent_validation", "No independent test set."),
                                         inf("P9", "design_population", "Cases were symptomatic.")]}
    b = {"claim_id": "C2", "citations": list(a["citations"])}
    assert _key_issue(a, {}, used) != _key_issue(b, {}, used)               # no repeated row when another exists
