"""Never fail a paper: odd folders must still give a valid 7-section dossier. No model calls (the model is stubbed)."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import auditor.llm as llm  # noqa: E402
from auditor import config  # noqa: E402
from auditor.authorcode import run_author_code  # noqa: E402
from auditor.ingest import ingest  # noqa: E402
from auditor.runner import review_paper  # noqa: E402

SECTIONS = ["## 1. Summary", "## 2. Main claims", "## 3. Evidence check", "## 4. Data and code check",
            "## 5. Reporting gaps and missing information", "## 6. Questions for the authors", "## 7. Recommendation"]


def text_pdf(path: Path, text: str):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(pymupdf.Rect(50, 50, 550, 800), text, fontsize=10)
    doc.save(path)


def scanned_pdf(path: Path):
    """A page with only an image: no text layer, as a scanned paper."""
    import pymupdf
    src = pymupdf.open()
    src.new_page().insert_text((60, 80), "Results: 18 of 149 (12%) responded.", fontsize=14)
    png = src[0].get_pixmap(dpi=100).tobytes("png")
    doc = pymupdf.open()
    doc.new_page().insert_image(pymupdf.Rect(0, 0, 595, 842), stream=png)
    doc.save(path)


@pytest.fixture
def no_model(monkeypatch):
    """Every model call fails, as with an exhausted quota; the 15 s claims-retry pause is skipped."""
    async def fail(*a, **k):
        raise llm.LLMError("stub: model unavailable")
    monkeypatch.setattr(llm, "_generate", fail)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s, *a: real_sleep(0))
    monkeypatch.setattr(config, "RUN_CODE_TIMEOUT_S", 5)


def review(folder: Path, out: Path) -> tuple[dict, str]:
    S = asyncio.run(review_paper(folder, out))
    d = out / folder.name
    return json.loads((d / "dossier.json").read_text(encoding="utf-8")), (d / "dossier.md").read_text(encoding="utf-8")


def assert_valid(md: str, dj: dict):
    for s in SECTIONS:
        assert s in md, f"missing section {s}"
    assert "Accept" not in md.split("## 7. Recommendation")[1].splitlines()[2]   # never accept an unreviewed paper
    assert dj.get("ledger", {}).get("llm_calls", 0) == 0


def test_odd_folder_still_gives_dossier(tmp_path, no_model):
    f = tmp_path / "odd_paper"
    (f / "data").mkdir(parents=True)
    text_pdf(f / "paper.pdf", "Abstract. We found that 18 of 149 (12%) patients responded, t(30) = 2.10, P = 0.044.")
    scanned_pdf(f / "supplement_scan.pdf")
    (f / "broken.pdf").write_bytes(b"%PDF-1.4 this is not really a pdf")
    (f / "data" / "weird.xyz").write_bytes(bytes(range(256)) * 10)        # unknown format
    (f / "data" / "corrupt.xlsx").write_bytes(b"PK\x03\x04 not a real workbook")
    (f / "data" / "empty.csv").write_text("", encoding="utf-8")
    (f / "data" / "ok.csv").write_text("group,score\na,1\nb,2\n", encoding="utf-8")
    dj, md = review(f, tmp_path / "out")
    assert_valid(md, dj)
    assert "Not determined" in md
    # the system's own failures are never blamed on the authors
    q = md.split("## 6. Questions for the authors")[1].split("## 7.")[0]
    assert "stub" not in q and "could not read" not in q


def test_scanned_page_flagged_for_ocr(tmp_path):
    f = tmp_path / "scan"
    f.mkdir()
    scanned_pdf(f / "paper.pdf")
    ing = ingest(f)
    assert ing["docs"][0]["pages"][0]["needs_ocr"] is True


def test_huge_csv_is_sampled_not_loaded(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAX_FILE_BYTES_FULL", 10_000)    # pretend 10 KB is huge
    f = tmp_path / "big"
    f.mkdir()
    text_pdf(f / "paper.pdf", "Abstract. Text.")
    with open(f / "big.csv", "w", encoding="utf-8") as h:
        h.write("id,value\n")
        for i in range(50_000):
            h.write(f"{i},{i % 7}\n")
    (f / "big.json").write_text(json.dumps({"x": list(range(10_000))}), encoding="utf-8")
    ing = ingest(f)
    prof = {e["path"]: e.get("profile") for e in ing["inventory"]}
    assert prof["big.csv"]["sampled"] is True and prof["big.csv"]["tables"][0]["n_rows"] <= config.SAMPLE_ROWS
    assert "too large" in prof["big.json"]["unreadable"]


def test_author_code_runs_on_copy_with_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RUN_CODE_TIMEOUT_S", 3)
    f = tmp_path / "code_paper"
    f.mkdir()
    (f / "data.csv").write_text("x\n1\n2\n3\n", encoding="utf-8")
    (f / "analysis.py").write_text(
        "import csv\nxs=[int(r['x']) for r in csv.DictReader(open('data.csv'))]\n"
        "open('result.txt','w').write(str(sum(xs)/len(xs)))\nopen('data.csv','w').write('tampered')\nprint('mean', sum(xs)/len(xs))\n",
        encoding="utf-8")
    (f / "run_forever.py").write_text("while True:\n    pass\n", encoding="utf-8")
    (f / "crash.py").write_text("raise SystemExit('boom')\n", encoding="utf-8")
    keep = tmp_path / "keep"
    runs = {r["file"]: r for r in run_author_code(f, ["analysis.py", "run_forever.py", "crash.py"], keep)}
    assert runs["analysis.py"]["returncode"] == 0 and "mean 2.0" in runs["analysis.py"]["stdout_tail"]
    assert "result.txt" in runs["analysis.py"]["outputs"]
    assert "timed out" in runs["run_forever.py"]["status"]
    assert runs["crash.py"]["returncode"] != 0
    assert (f / "data.csv").read_text(encoding="utf-8") == "x\n1\n2\n3\n"     # original folder untouched



def test_every_prompt_placeholder_is_filled(tmp_path, monkeypatch):
    """Regression (found by a local-model plumbing run): a prompt placeholder with no value crashed the inference step.
    Each model step is called on a small paper state; the stub model records the prompt and returns empty JSON."""
    import re
    from auditor.analysis import analyse
    from auditor.inference import check_inference
    from auditor.ledger import Ledger
    seen = []

    async def stub(msgs, js, images, **k):
        seen.append(msgs[0])
        return json.dumps({"claims": [], "questions": [], "numbers": [], "targets": [], "comparisons": [], "title": "", "summary": "", "datasets": []})
    monkeypatch.setattr(llm, "_generate", stub)
    f = tmp_path / "p"
    f.mkdir()
    text_pdf(f / "paper.pdf", "Abstract. We found that 18 of 149 (12%) patients responded.")
    S = {"ing": ingest(f), "failures": [], "checks": [],
         "claims": [{"id": "C1", "text": "x", "conditions": "", "importance": "core", "page": 1}]}
    asyncio.run(analyse(S, Ledger("t")))
    asyncio.run(check_inference(S, Ledger("t")))
    assert len(seen) == 2
    for prompt in seen:
        assert not re.search(r"\{[a-z_]+\}", prompt), "unfilled placeholder in a prompt"


ROOT = Path(__file__).resolve().parents[1]
COPY_LIMIT = 60          # normalized characters: a longer run shared with a starter PDF counts as a copied sentence


def _norm_text(t: str) -> str:
    import re
    t = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", t)          # line-end hyphenation in PDF text
    t = re.sub(r"(\w)- (\w)", r"\1\2", t)
    t = re.sub(r"[^0-9a-z]+", " ", t.lower())
    return re.sub(r" +", " ", t).strip()


def _copied_from_starter_pdfs() -> list[str]:
    import subprocess
    import pymupdf
    pdfs = sorted((ROOT / "starter").rglob("*.pdf"))
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, text=True)
    if not pdfs or out.returncode:
        return []
    text = ""
    for p in pdfs:
        with pymupdf.open(p) as d:
            text += " " + _norm_text("\n".join(pg.get_text() for pg in d))
    shingles = {text[i:i + COPY_LIMIT] for i in range(len(text) - COPY_LIMIT + 1)}
    found = []
    for f in (ROOT / x for x in out.stdout.splitlines()):
        try:
            t = _norm_text(f.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, OSError):
            continue
        hit = next((t[i:i + COPY_LIMIT] for i in range(len(t) - COPY_LIMIT + 1) if t[i:i + COPY_LIMIT] in shingles), None)
        if hit:
            found.append(f"{f.relative_to(ROOT).as_posix()}: '{hit}'")
    return found


def test_no_starter_paper_content_in_package():
    """Rule 5b: nothing about the starter papers (names, topics, their numbers) in prompts or code."""
    import re
    banned = re.compile(r"cancerseek|meigs|strittmatter|parsons|mathys|apoe|glioblastoma|idh1|"
                        r"\b(?:812|805|1005|626)\b|69 to 98|>99%|99%", re.I)
    pkg = Path(__file__).resolve().parents[1] / "auditor"
    hits = [f"{p.name}:{i}" for p in pkg.glob("*.py") for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if banned.search(line)]
    assert hits == [], hits
    # The papers may not be redistributed: no public file (tracked, or committable) may share a run of more than
    # 60 characters with a starter PDF. Quotes needed for evaluation live in tests/private/ (git-ignored).
    # Runs only where the starter papers are present (they are never committed).
    copied = _copied_from_starter_pdfs()
    assert copied == [], "text copied from a starter PDF:\n" + "\n".join(copied)


def test_public_reference_files_match_the_private_ones_except_the_text():
    """tests/expected.json and tests/adjudications.json are the private files minus the papers' text: same ids,
    pages, labels, tiers and decisions."""
    import json
    priv = ROOT / "tests" / "private"
    if not (priv / "expected.json").exists():
        pytest.skip("tests/private/ not present")
    load = lambda p: json.loads(p.read_text(encoding="utf-8"))
    pub, full = load(ROOT / "tests" / "expected.json"), load(priv / "expected.json")
    text = {"claim", "quote", "paraphrase"}
    for pid, p in full["papers"].items():
        q = pub["papers"][pid]
        assert [{k: v for k, v in c.items() if k not in text} for c in p["claims"]] == \
               [{k: v for k, v in c.items() if k not in text} for c in q["claims"]]
        assert all(len(c["paraphrase"].split()) <= 12 and "quote" not in c for c in q["claims"])
        assert [{k: v for k, v in f.items() if k != "quote"} for f in p.get("expected_flags", [])] == q.get("expected_flags", [])
        assert {k: v for k, v in p.items() if k not in ("claims", "expected_flags")} == \
               {k: v for k, v in q.items() if k not in ("claims", "expected_flags")}
    atext = {"expected_claim", "expected_quote", "extracted_text", "extracted_quote", "pair_key",
             "expected_paraphrase", "extracted_paraphrase"}
    pa, fa = load(ROOT / "tests" / "adjudications.json"), load(priv / "adjudications.json")
    assert [{k: v for k, v in i.items() if k not in atext} for i in fa["items"]] == \
           [{k: v for k, v in i.items() if k not in atext} for i in pa["items"]]


def test_claims_prompt_splits_application_conclusions():
    from auditor.claims import PROMPT
    for k in ("APPLICATION or IMPLICATION", "screening", "causation", "generalization to other populations"):
        assert k in PROMPT


def test_application_claims_field_is_required_and_explicit():
    from auditor.schemas import ClaimsOut
    js = ClaimsOut.model_json_schema()
    assert "application_claims" in js["required"]
    import pydantic
    with pytest.raises(pydantic.ValidationError):
        ClaimsOut.model_validate({"title": "T", "summary": "S", "claims": [], "datasets": []})
    assert ClaimsOut.model_validate({"title": "T", "summary": "S", "claims": [], "datasets": [],
                                     "application_claims": []}).application_claims == []


def test_application_claims_merged_kept_under_cap_and_deduplicated():
    from auditor import config
    from auditor.claims import merge_application_claims
    from auditor.schemas import ClaimOut
    page = ("Marker X was elevated in 41% of the cohort. Therefore marker X can guide treatment decisions in clinics. "
            "The effect was seen in all sites.")
    ing = {"docs": [{"doc": "paper.pdf", "role": "paper", "pages": [{"page": 1, "text": page}]}]}

    def claim(text, quote, imp="secondary"):
        return {"text": text, "quote": quote, "doc": "paper.pdf", "page": 1, "section": "Results", "conditions": "",
                "needs": ["paper"], "importance": imp}
    claims = [claim("Marker X was elevated in 41% of the cohort", "Marker X was elevated in 41% of the cohort.", "core")]
    claims += [claim(f"Secondary finding number {i} about site {i}", "The effect was seen in all sites.")
               for i in range(config.MAX_CLAIMS - 1)]
    app = ClaimOut(text="Marker X can guide treatment decisions", quote="Therefore marker X can guide treatment decisions in clinics.",
                   doc="paper.pdf", page=1, section="Abstract", conditions="", needs=["paper"], importance="core")
    dup = ClaimOut(text="Marker X was elevated in 41% of the cohort", quote="Marker X was elevated in 41% of the cohort.",
                   doc="paper.pdf", page=1, section="Abstract", conditions="", needs=["paper"], importance="core")
    fake = ClaimOut(text="Marker X cures disease", quote="Marker X cures every disease.",
                    doc="paper.pdf", page=1, section="Abstract", conditions="", needs=["paper"], importance="core")
    out, rec, over = merge_application_claims(claims, [app, dup, fake], ing)
    # 7 findings + 2 application claims (the marked duplicate and the added one): separate caps, nothing displaced
    assert len(out) == config.MAX_CLAIMS - 1 + 2 and over == []
    assert any(c["text"] == app.text and c["kind"] == "application" for c in out)     # added, survives the cap
    assert out[0]["kind"] == "application"                                           # duplicate marks the existing one
    assert [r["status"] for r in rec] == ["added", "already listed", "dropped: quote not found verbatim"]


def _field_case(findings, apps):
    """Synthetic paper: every quote is on page 1. findings/apps are (text, importance)."""
    from auditor.schemas import ClaimOut
    page = " ".join(f"{t}." for t, _ in findings + apps)
    ing = {"docs": [{"doc": "paper.pdf", "role": "paper", "pages": [{"page": 1, "text": page}]}]}
    claims = [{"text": t, "quote": f"{t}.", "doc": "paper.pdf", "page": 1, "section": "Results", "conditions": "",
               "needs": ["paper"], "importance": imp} for t, imp in findings]
    app_out = [ClaimOut(text=t, quote=f"{t}.", doc="paper.pdf", page=1, section="Abstract", conditions="",
                        needs=["paper"], importance=imp) for t, imp in apps]
    return claims, app_out, ing


@pytest.mark.parametrize("findings,apps", [
    # ecology: 9 findings (secondary listed early), 3 implications
    ([("Bee visitation fell 34 percent at warmed plots", "secondary"), ("Seed set dropped in 12 of 15 species", "core"),
      ("Flowering advanced by nine days per degree", "core"), ("Soil moisture did not differ between treatments", "secondary"),
      ("Pollinator richness declined along the gradient", "core"), ("Bumblebees shifted to earlier flowers", "core"),
      ("Nectar volume was unchanged", "secondary"), ("Mismatch grew with latitude", "core"),
      ("Solitary bees were most affected", "core")],
     [("Warming will threaten crop pollination worldwide", "secondary"),
      ("Managers should plant early flowering strips", "core"), ("Results generalize to alpine meadows", "core")]),
    # economics: 10 core findings, 4 policy implications
    ([(f"Minimum wage rise of {i} dollars raised teen earnings in county group {i}", "core") for i in range(1, 11)],
     [("Policymakers can raise wages without job losses", "core"), ("Results apply to national policy", "secondary"),
      ("The rise caused lower turnover", "core"), ("Other countries should adopt the rule", "secondary")]),
    # materials: few findings, many implications
    ([("Tensile strength reached 1.2 gigapascals", "core"), ("Grain size was below 50 nanometres", "secondary")],
     [("The alloy is ready for aircraft use", "secondary"), ("Process scales to industry", "secondary"),
      ("The alloy will replace titanium", "core")]),
])
def test_claim_caps_findings_and_applications_separate(findings, apps):
    from auditor import config
    from auditor.claims import merge_application_claims
    claims, app_out, ing = _field_case(findings, apps)
    out, rec, over = merge_application_claims(claims, app_out, ing)
    kept_f = [c for c in out if c.get("kind") != "application"]
    kept_a = [c for c in out if c.get("kind") == "application"]
    # findings: cap, core before secondary, never displaced by applications
    assert len(kept_f) == min(len(findings), config.MAX_CLAIMS)
    n_core = sum(imp == "core" for _, imp in findings)
    assert sum(c["importance"] == "core" for c in kept_f) == min(n_core, config.MAX_CLAIMS)
    # applications: own cap, core first
    assert len(kept_a) == min(len(apps), config.MAX_APPLICATION_CLAIMS)
    a_core = sum(imp == "core" for _, imp in apps)
    assert sum(c["importance"] == "core" for c in kept_a) == min(a_core, config.MAX_APPLICATION_CLAIMS)
    # every claim is either kept or logged as dropped at the limit
    assert len(out) + len(over) == len(findings) + len(apps)
    assert all(o["reason"] == "dropped: claim limit" for o in over)
    assert sum(r["status"] == "dropped: claim limit" for r in rec) == sum(o["kind"] == "application" for o in over)
    assert all("_claim" not in r for r in rec)


def test_anthropic_temperature_sent_then_dropped_for_models_that_reject_it():
    from auditor import llm
    req = llm.build_anthropic_request(["P"], {"type": "object", "properties": {}}, [], "m", temperature=0.0)
    assert req["temperature"] == 0.0
    assert "temperature" not in llm.build_anthropic_request(["P"], {"type": "object", "properties": {}}, [], "m")
    assert llm.temperature_rejected(400, '{"message":"temperature: non-default values are not supported"}')
    assert not llm.temperature_rejected(400, '{"message":"max_tokens too large"}')
    assert not llm.temperature_rejected(429, "temperature")


# ---- stated denominators: 'k of N <noun> (p%)' proves N is the base of p%, in any field; sibling quotes of the claim
import pytest as _pt
from auditor.reproduce import alignment_guard as _guard, sibling_quotes as _sib, stated_fraction_denominators as _fd


@_pt.mark.parametrize("text,reported,expected", [
    ("Overall, 18 of 149 tumors (12%) carried the variant", "12%", {149}),
    ("nests failed in 9 of 60 colonies (15%) after the storm", "15%", {60}),
    ("defaults rose: 42/300 firms (14%) missed a payment", "14%", {300}),
    ("3 of 40 alloys (20%) cracked", "20%", set()),                      # 3/40 is 7.5%: not a base of 20%
    ("18 of 149 tumors (12%)", "50%", set()),                               # a different percentage
])
def test_stated_fraction_denominators(text, reported, expected):
    assert _fd(text, reported) == expected


@_pt.mark.parametrize("field,stated_q,headline_q,n_bad,n_ok", [
    ("oncology", "Overall, 18 of 149 tumors (12%) carried the variant in gene X.", "Gene X was mutated in 12% of patients.", 21, 149),
    ("ecology", "Nest failure was seen in 9 of 60 colonies (15%).", "Nest failure affected 15% of colonies.", 12, 60),
    ("economics", "Overall 42/300 firms (14%) defaulted.", "The default rate was 14%.", 50, 300),
])
def test_headline_percentage_uses_denominator_stated_elsewhere_for_the_claim(field, stated_q, headline_q, n_bad, n_ok):
    t1 = {"target_id": "T1", "claim_id": "C1", "reported_value": "x%", "quote": stated_q, "description": ""}
    pct = stated_q.split("(")[1].split(")")[0] if "(" in stated_q else ""
    t1["reported_value"] = pct
    g1 = {"target_id": "G1", "claim_id": "C1", "reported_value": pct, "quote": headline_q, "description": ""}
    other_claim = {**t1, "target_id": "T9", "claim_id": "C2"}
    tg = {**g1, "sibling_quotes": _sib(g1, [t1, g1, other_claim])}
    assert _sib(g1, [t1, g1, other_claim]) == [stated_q]                 # same claim and value only
    assert any("denominator differs" in r for r in _guard({"aligned": True, "n_used": n_bad, "note": ""}, tg))
    assert _guard({"aligned": True, "n_used": n_ok, "note": ""}, tg) == []


@pytest.mark.parametrize("field,desc,reported,defs", [
    ("genetics", "Z statistic comparing allele frequency between cases and controls", "2.44", ["pooled", "unpooled"]),
    ("ecology", "chi-square for nest success between years", "7.9", ["pearson", "yates"]),
    ("economics", "t statistic for the wage gap", "3.1", ["welch", "student"]),
])
def test_unreproduced_test_statistic_becomes_a_question_when_other_values_reproduce(field, desc, reported, defs):
    from auditor.dossier import finalize_text
    runs = [{"target_id": "T1", "claim_id": "C1", "description": "group frequency", "reported": "0.50", "computed": 0.5,
             "file": "d.csv", "page": 2, "match": True, "aligned": True, "pointer_verified": True},
            {"target_id": "T2", "claim_id": "C1", "description": desc, "reported": reported, "computed": 9.9,
             "file": "d.csv", "page": 2, "match": False, "aligned": False, "pointer_verified": True,
             "definition_fit": {"status": "none", "definitions": defs, "fitting": [], "targets": ["T2"]}}]
    S = {"claims": [{"id": "C1", "text": "x"}], "summary_draft": "s", "questions": [], "runs": runs, "verdicts": []}
    finalize_text(S)
    q = S["questions"][0]
    assert q["claim_id"] == "C1" and f"reported {reported}" in q["question"]
    assert "reproduce 1 other value" in q["question"] and "Which test or formula" in q["question"]
    assert all(d in q["question"] for d in defs)
    assert not any("gives 9.9" in x["question"] for x in S["questions"])     # not presented as a mismatch


# ---------------------------------------------------------------- adjusted vs crude (8 Dec, Meigs C8)

@pytest.mark.parametrize("field,quote,context,note", [
    ("medicine", "Independent of other clinical factors, participants in the top score group had 2.6 times the risk.",
     "", "Unadjusted risk ratio of cumulative incidence; paper's 2.6 is sex-adjusted OR"),
    ("economics", "The gender wage gap was 12%.", "Estimates come from an OLS regression controlling for education, "
     "experience and region.", "mean wage difference between groups"),
    ("ecology", "Nest survival was 1.8-fold higher in restored plots.", "Effects were estimated with a mixed model "
     "including year as a random effect and adjusted for clutch size.", "crude ratio of survival proportions"),
    ("epidemiology", "The hazard ratio for death was 0.71.", "In the multivariable Cox model ...", "events / person-years ratio"),
])
def test_adjusted_paper_value_vs_crude_script_is_not_comparable(field, quote, context, note):
    from auditor.reproduce import alignment_guard
    run = {"aligned": True, "note": note, "filter": "", "n_used": None, "computed": 2.49}
    t = {"description": "effect estimate", "quote": quote, "context": context, "reported_value": "2.6"}
    assert any("adjusted or model-based" in r for r in alignment_guard(run, t)), field


@pytest.mark.parametrize("quote,context,note", [
    # the paper reports a crude value
    ("The crude odds ratio was 2.1.", "Adjusted estimates are in Table 3.", "2x2 table odds ratio"),
    # the script fitted the adjusted model itself
    ("The adjusted odds ratio was 2.1.", "", "logistic regression adjusted for age and sex (statsmodels)"),
    # a count or a proportion is not an adjusted quantity, even with 'adjusted' nearby
    ("Only 7 of 812 control samples were flagged.", "Models were adjusted for age.", "count of positives"),
])
def test_adjusted_rule_does_not_fire_when_metrics_agree_or_value_is_a_count(quote, context, note):
    from auditor.reproduce import adjusted_vs_crude
    run = {"aligned": True, "note": note, "filter": ""}
    assert adjusted_vs_crude(run, {"description": "", "quote": quote, "context": context}) is None


def test_text_around_finds_the_paper_text_near_a_quote():
    from auditor.reproduce import text_around
    page = ("Methods ... " * 20 + "In logistic models adjusted for sex, participants in the top score group "
            "had 2.6 times the risk of the outcome. " + "Discussion ... " * 20)
    ing = {"docs": [{"doc": "paper.pdf", "pages": [{"page": 10, "text": page}]}]}
    ctx = text_around(ing, "paper.pdf", 10, "participants in the top score group had 2.6 times the risk of the outcome.")
    assert "adjusted for sex" in ctx


# ---------------------------------------------------------------- 'k of N' denominator coverage (8 Dec, CancerSEEK C3)

@pytest.mark.parametrize("quote,k,n", [
    ("Specificity exceeded 99%, with just 7 of 812 control samples flagged.", "7", 812),
    ("Nests failed in 31 of 1,204 monitored burrows.", "31", 1204),
    ("Of the firms surveyed, 45 out of 380 reported layoffs.", "45", 380),
])
def test_denominator_used_by_a_reproduced_count_is_covered(quote, k, n):
    from auditor.verdict import coverage
    claim = {"id": "C1", "text": quote, "quote": quote}
    run = {"target_id": "T1", "reported": k, "match": True, "pointer_verified": True, "aligned": True, "n_used": n}
    cov = coverage(claim, [run])
    assert float(n) in cov["matched"] and float(n) not in cov["missing"]
    run2 = dict(run, n_used=n - 1)                      # a different denominator never covers N
    assert float(n) in coverage(claim, [run2])["missing"]


def test_adjusted_rule_does_not_fire_for_a_value_read_from_the_papers_own_table():
    from auditor.reproduce import adjusted_vs_crude
    run = {"aligned": True, "note": "Read directly from table. ", "filter": "row for model Clin"}
    t = {"description": "P value for the difference in C statistic in the model adjusted for sex",
         "quote": "In a model adjusted for sex, the C statistic was 0.595 without the score and 0.615 with it (P = 0.11).",
         "context": ""}
    assert adjusted_vs_crude(run, t) is None


def test_text_around_handles_words_hyphenated_at_line_ends():
    from auditor.reproduce import ADJUSTED_TEXT, text_around
    page = ("Adjust-\nment for family history did not change the estimate. Regardless of other factors, par-\n"
            "ticipants in the top score group had 2.6 times the risk of the outcome.")
    ing = {"docs": [{"doc": "p.pdf", "pages": [{"page": 3, "text": page}]}]}
    ctx = text_around(ing, "p.pdf", 3, "participants in the top score group had 2.6 times the risk of the outcome.")
    assert "Adjustment for family history" in ctx and ADJUSTED_TEXT.search(ctx)
