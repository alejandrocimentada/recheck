"""Unit tests for the consistency checks: synthetic numbers, true positives and false-accusation guards."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor.forensic import check_ci, check_proportion, check_test_stat, interval, parse_p  # noqa: E402
from auditor.quotes import quote_on_text  # noqa: E402
from auditor.reproduce import compare  # noqa: E402


def r(x):
    return x["result"]


# ---- rounding
def test_interval_rounding():
    assert interval("35") == (34.5, 35.5)
    lo, hi = interval("0.014")
    assert abs(lo - 0.0135) < 1e-12 and abs(hi - 0.0145) < 1e-12
    lo, hi = interval("4.6x10-5")
    assert abs(lo - 4.55e-5) < 1e-12 and abs(hi - 4.65e-5) < 1e-12


def test_parse_p():
    assert parse_p("<0.001") == ("<", (0.0, 0.001))
    assert parse_p("=0.49")[0] == "="


# ---- percentages
def test_pct_pass_and_rounding():
    assert r(check_proportion({"k": "18", "n": "149", "percent": "12"})) == "pass"
    assert r(check_proportion({"k": "7", "n": "812", "percent": "0.9"})) == "pass"


def test_pct_planted_error():
    assert r(check_proportion({"k": "18", "n": "149", "percent": "15"})) == "inconsistent"


def test_pct_hedge_is_not_an_accusation():
    x = {"k": "9", "n": "19", "percent": "50", "prefix": "of age, nearly ", "quote": "50% (9 of 19)"}
    assert r(check_proportion(x)) == "pass"


def test_pct_truncation_is_ambiguous():
    # 2/3 = 66.67% -> reported 66% only if truncated
    assert r(check_proportion({"k": "2", "n": "3", "percent": "66"})) == "ambiguous"


# ---- p from statistic
def test_z_two_sided():
    assert r(check_test_stat({"stat_type": "z", "value": "2.44", "p": "=0.014", "df": ""})) == "pass"


def test_t_planted_error():
    # t(30)=2.10 gives p~0.044 two-sided; reported p=0.001 is impossible under any reading
    assert r(check_test_stat({"stat_type": "t", "value": "2.10", "df": "30", "p": "=0.001"})) == "inconsistent"


def test_one_sided_only_is_ambiguous():
    # t(30)=2.10: two-sided 0.044, one-sided 0.022 -> reported 0.02 only matches one-sided
    assert r(check_test_stat({"stat_type": "t", "value": "2.10", "df": "30", "p": "=0.02"})) == "ambiguous"


def test_chi2_without_df_is_skipped():
    assert r(check_test_stat({"stat_type": "chi2", "value": "5.1", "df": "", "p": "=0.02"})) == "skip"


# ---- CIs
def test_ci_ratio_log_symmetric():
    assert r(check_ci({"stat_type": "odds ratio", "value": "1.12", "ci_low": "1.07", "ci_high": "1.17"})) == "pass"


def test_ci_outside():
    assert r(check_ci({"stat_type": "HR", "value": "0.40", "ci_low": "0.50", "ci_high": "0.90"})) == "inconsistent"


def test_ci_asymmetric_ratio_is_only_ambiguous():
    assert r(check_ci({"stat_type": "OR", "value": "1.10", "ci_low": "1.05", "ci_high": "2.00"})) == "ambiguous"


# ---- quote gate
def test_quote_gate_normalisation():
    page = "The speciﬁcity was greater than 99%: only 7 of 812 healthy con-\ntrols scored positive"
    assert quote_on_text("specificity was greater than 99%: only 7 of 812 healthy controls", page)
    assert not quote_on_text("specificity was greater than 98%", page)


# ---- recompute comparison
def test_compare_rounding_and_percent():
    assert compare("99%", 99.14)["match"] is True
    assert compare("0.62", 62.3)["match"] is True       # fraction vs percent reading
    assert compare("70%", 64.9)["match"] is False


# ---- GRIM and sample sizes (no false accusations: both can only be 'ambiguous')
from auditor.forensic import grim, sample_size_checks, run_checks  # noqa: E402


def test_grim_possible_and_impossible():
    assert grim("3.45", "20")["result"] == "pass"         # 69/20 = 3.45
    assert grim("3.48", "20")["result"] == "ambiguous"    # k/20 has steps of 0.05: 3.48 impossible
    assert grim("3.48", "200")["result"] == "skip"        # n >= 10^decimals: uninformative


def test_grim_needs_integer_flag():
    nums = [{"id": "N1", "kind": "mean_sd", "value": "3.48", "n": "20", "quote": "q", "doc": "p", "page": 1}]
    assert run_checks(nums) == []
    nums[0]["integer_data"] = True
    assert run_checks(nums)[0]["result"] == "ambiguous"


def test_sample_size_difference_is_a_question():
    nums = [{"id": "N1", "kind": "sample_size", "n": "2377", "quote": "q", "doc": "p", "page": 1},
            {"id": "N2", "kind": "sample_size", "n": "2434", "quote": "q", "doc": "p", "page": 5}]
    out = sample_size_checks(nums, {"C1": {"number_ids": ["N1", "N2"]}})
    assert len(out) == 1 and out[0]["result"] == "ambiguous" and "2377" in out[0]["detail"]


# ---- recompute alignment guards (regressions from the first Claude run: two false contradictions)
from auditor.reproduce import alignment_guard  # noqa: E402


def test_guard_denominator_and_degenerate():
    t = {"description": "Fraction of primary tumors with at least one mutation, out of 805 tumors", "quote": "", "reported_value": "82%"}
    issues = alignment_guard({"aligned": True, "note": "with mut 658 of 658", "n_used": 658, "computed": 100}, t)
    assert any("denominator" in i for i in issues) and any("degenerate" in i for i in issues)


def test_guard_script_hedge():
    t = {"description": "Median per-type top-two accuracy (626 patients)", "quote": "", "reported_value": "83%"}
    assert alignment_guard({"aligned": True, "note": "heuristic columns", "n_used": 626, "computed": 77.5}, t)


def test_guard_passes_clean_run():
    t = {"description": "Healthy controls positive, out of the 812 healthy controls", "quote": "", "reported_value": "7 of 812"}
    assert alignment_guard({"aligned": True, "note": "", "n_used": 812, "computed": 7}, t) == []


def test_several_numbers_cannot_be_matched():
    assert compare("69 to 98%", 68.9)["match"] is None
    assert compare("73% stage II; 78% stage III", 72.9)["match"] is None
    assert compare("7 of 812", 7)["match"] is True
