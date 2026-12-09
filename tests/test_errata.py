"""Corrections/errata in the paper folder are evidence (rule 5a); other notices stay excluded (5b).
Synthetic PDFs from several fields; the model call is mocked."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor import config, errata  # noqa: E402
from auditor.ingest import ingest, notice_kind  # noqa: E402


def _pdf(path: Path, text: str):
    import pymupdf
    d = pymupdf.open()
    d.new_page().insert_text((50, 72), text, fontsize=10)
    d.save(path)


@pytest.mark.parametrize("name,text,kind", [
    ("notice.pdf", "Author Correction\nIn Table 2 of this Article, the P value for marker 7 was 0.03; it should be 0.3.", "correction"),
    ("notice.pdf", "Erratum\nIn the article on soil carbon, Fig. 3 axis units should read Mg ha-1.", "correction"),
    ("corrigendum_2020.pdf", "Notice\nThe sample size in the abstract should read 412.", "correction"),
    ("notice.pdf", "Retraction Note\nThe authors retract this article.", "excluded"),
    ("commentary.pdf", "Comment on the wage study\nWe argue that the estimates are biased.", "excluded"),
    ("peer_review_file.pdf", "Reviewer comments\nThe authors should add controls.", "excluded"),
    ("main.pdf", "Minimum wages and teen employment\nAbstract. We study 300 counties.", None),
])
def test_notice_kind(tmp_path, name, text, kind):
    p = tmp_path / name
    _pdf(p, text)
    assert notice_kind(name, p)[0] == kind


def _folder(tmp_path):
    f = tmp_path / "paper"
    f.mkdir()
    _pdf(f / "paper.pdf", "Warming and pollinators\nAbstract. Seed set fell in 12 of 15 species. " + "Body text. " * 200)
    _pdf(f / "erratum.pdf", "Erratum\nIn the Abstract, '12 of 15 species' should read '11 of 15 species'.")
    _pdf(f / "retraction_notice.pdf", "Retraction Note\nThis article is retracted.")
    return f


def test_ingest_keeps_corrections_apart_from_paper_text(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USE_CORRECTIONS", True)
    ing = ingest(_folder(tmp_path))
    assert [d["doc"] for d in ing["corrections"]] == ["erratum.pdf"]
    assert "erratum.pdf" not in [d["doc"] for d in ing["docs"]]           # never mixed into the paper's own text
    assert [x["path"] for x in ing["excluded"]] == ["retraction_notice.pdf"]
    assert next(e for e in ing["inventory"] if e["path"] == "erratum.pdf").get("correction")


def test_setting_excludes_corrections(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "USE_CORRECTIONS", False)
    ing = ingest(_folder(tmp_path))
    assert ing["corrections"] == []
    ex = {x["path"]: x["reason"] for x in ing["excluded"]}
    assert "AUDITOR_USE_CORRECTIONS=0" in ex["erratum.pdf"] and "retraction_notice.pdf" in ex


ERR_TEXT = ("Correction\nIn the originally published version of this Article, Table 2 reported the elasticity of teen "
            "employment as -0.21; the correct value is -0.12. The conclusions are unchanged.")


def _S():
    return {"claims": [{"id": "C1", "text": "Teen employment elasticity was -0.21.", "quote": "elasticity of -0.21"},
                       {"id": "C2", "text": "Effects were similar across regions.", "quote": "similar across regions"}],
            "ing": {"corrections": [{"doc": "correction.pdf", "role": "correction",
                                     "pages": [{"page": 1, "text": ERR_TEXT}]}]}}


def test_errata_changes_quote_checked_and_flag_the_claim(monkeypatch):
    out = errata.ErrataOut(changes=[
        errata.ErratumChange(claim_ids=["C1", "C9"], location_in_paper="Table 2", original="-0.21", corrected="-0.12",
                             quote="Table 2 reported the elasticity of teen employment as -0.21; the correct value is -0.12.",
                             doc="correction.pdf", page=1),
        errata.ErratumChange(claim_ids=["C2"], location_in_paper="Fig. 4", original="", corrected="regional effects differ",
                             quote="Figure 4 showed the wrong regions.", doc="correction.pdf", page=1),   # not in the text
    ])
    calls = []

    async def fake_call_json(prompt, schema, **kw):
        calls.append(kw)
        return out
    monkeypatch.setattr(errata, "call_json", fake_call_json)
    S = _S()
    asyncio.run(errata.read_errata(S, ledger=None))
    ch = S["errata"]["changes"]
    assert len(ch) == 1 and ch[0]["claim_ids"] == ["C1"] and ch[0]["unknown_claim_ids"] == ["C9"]
    assert ch[0]["doc"] == "correction.pdf" and ch[0]["page"] == 1
    assert S["errata"]["dropped"][0]["reason"] == "quote not found verbatim in the correction"
    assert calls[0]["step"] == "1b_errata"
    probs = errata.errata_problems(S)
    assert probs[0]["type"] == "erratum" and probs[0]["claims"] == ["C1"]
    assert "-0.12" in probs[0]["text"] and probs[0]["quote"] in ERR_TEXT.replace("\n", " ")


def test_no_corrections_no_call(monkeypatch):
    async def boom(*a, **k):
        raise AssertionError("no model call without a correction")
    monkeypatch.setattr(errata, "call_json", boom)
    S = _S()
    S["ing"]["corrections"] = []
    asyncio.run(errata.read_errata(S, ledger=None))
    assert S["errata"]["changes"] == [] and errata.errata_problems(S) == []
