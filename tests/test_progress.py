"""Progress mode: one plain-English line per finished step; display only."""
from auditor import config, progress


def _state():
    return {
        "paper_id": "p1",
        "ing": {"inventory": [1, 2, 3], "docs": [1], "corrections": []},
        "fetch": {"resources": [{"status": "downloaded", "files": [1, 2]},
                                {"status": "cited but not publicly accessible (HTTP 401)"},
                                {"status": "cited only in the README, not in the paper: not used"},
                                {"status": "could not be resolved (URLError)"}]},
        "claims": [{}] * 5, "claims_dropped": [{"reason": "quote not found verbatim in the paper"}],
        "claims_over_limit": [{}, {}],
        "numbers": [{}] * 4, "plan": {"C1": {"data_files": ["a.csv"]}, "C2": {"data_files": ["a.csv", "b.csv"]}},
        "checks": [{"result": "pass"}, {"result": "inconsistent"}],
        "runs": [{"match": True}, {"match": True}, {"match": False, "aligned": True}, {"match": False, "aligned": False}, {"match": None}],
        "errata": {"docs": [], "changes": []},
        "verdicts": [{"label": "Verified"}, {"label": "Verified"}, {"label": "Cannot be assessed"}],
        "recommendation": {"recommendation": "Minor revision", "confidence": "Medium"},
    }


def test_lines_are_plain_and_counted():
    S = _state()
    assert progress.line(S, "1_claims", True, 3) == ("Extracted 5 claims, each quote found word for word in the paper; "
                                                     "1 discarded because the quote was not in the paper; 2 over the claim limit. (3 s)")
    assert progress.line(S, "6_reproduce", True, 1).startswith("Recomputed 5 values from the data: 2 match the paper, 1 differ, 1 not comparable (the data hold a different population or denominator), 1 could not be compared.")
    assert "2 data files" in progress.line(S, "3_5_analysis", True, 0)
    assert "1 consistent, 1 inconsistent" in progress.line(S, "4_checks", True, 0)
    assert progress.line(S, "9_verdict", True, 0).startswith("Verdicts: 2 Verified, 1 Cannot be assessed. Recommendation: Minor revision")
    f = progress.line(S, "0b_fetch", True, 0)
    assert "downloaded 1 (2 files)" in f and "1 not publicly accessible" in f and "1 cited only in the README" in f and "1 could not be downloaded" in f


def test_silent_when_nothing_to_say_and_on_failure():
    S = _state()
    assert progress.line(S, "1b_errata", True, 0) is None       # no correction in the folder
    assert progress.line(S, "0_ocr", True, 0) is None           # no scanned page
    assert progress.line(S, "unknown_step", True, 0) is None
    assert "failed" in progress.line(S, "6_reproduce", False, 2)


def test_report_prints_only_when_enabled(monkeypatch, capsys):
    S = _state()
    before = repr(S)
    monkeypatch.setattr(config, "PROGRESS", False)
    progress.report(S, "1_claims", True, 1)
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(config, "PROGRESS", True)
    progress.report(S, "1_claims", True, 1)
    assert capsys.readouterr().out.startswith("  [p1] Extracted 5 claims")
    assert repr(S) == before                                    # display only: the state is untouched
