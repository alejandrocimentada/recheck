"""Step 4: field-agnostic consistency checks on the paper's own numbers (no raw data needed).

Rounding-aware: a reported value matches when the recomputed value rounds to it at the paper's own precision.
Strict rule: 'inconsistent' only when every input is reported and EVERY reasonable reading fails.
Otherwise the result is 'ambiguous' (goes to reporting gaps / questions), never a contradiction.

Methods credited: p-value recomputation as in statcheck (Nuijten et al. 2016); GRIM (Brown & Heathers 2016).
"""
from __future__ import annotations

import math
import re

PASS, INCONSISTENT, AMBIGUOUS, SKIP = "pass", "inconsistent", "ambiguous", "skip"


# ------------------------------------------------------------ rounding helpers

def parse_num(s: str) -> float | None:
    if s is None:
        return None
    s = str(s).strip().replace(",", "").replace("−", "-")
    m = re.match(r"^(-?\d*\.?\d+)\s*(?:[x×]\s*10\s*-\s*(\d+)|[eE](-?\d+))?$", s)
    if not m:
        return None
    v = float(m.group(1))
    if m.group(2):
        v *= 10 ** (-int(m.group(2)))
    elif m.group(3):
        v *= 10 ** int(m.group(3))
    return v


def interval(s: str) -> tuple[float, float] | None:
    """Range of true values that round to the printed value."""
    v = parse_num(s)
    if v is None:
        return None
    s = str(s).strip().replace(",", "")
    m = re.match(r"^-?(\d*)\.?(\d*)\s*(?:[x×]\s*10\s*-\s*(\d+))?", s)
    dec = len(m.group(2)) if m and "." in s.split("x")[0].split("×")[0] else 0
    exp = int(m.group(3)) if m and m.group(3) else 0
    half = 0.5 * 10 ** (-(dec + exp))
    return (v - half, v + half)


def overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return a[0] <= b[1] + 1e-12 and b[0] <= a[1] + 1e-12


def parse_p(p: str) -> tuple[str, tuple[float, float]] | None:
    """'=0.03' -> ('=', (0.025, 0.035)); '<0.001' -> ('<', (0, 0.001))."""
    m = re.match(r"^\s*(=|<|>|≤|≥|less than)\s*(.+)$", p or "")
    if not m:
        return None
    op, val = m.group(1), m.group(2).strip()
    v = parse_num(val)
    if v is None:
        return None
    if op in ("<", "≤", "less than"):
        return "<", (0.0, v)
    if op in (">", "≥"):
        return ">", (v, 1.0)
    iv = interval(val)
    return "=", (max(0.0, iv[0]), min(1.0, iv[1]))


# ------------------------------------------------------------ checks

def _p_from_stat(stat: str, val: float, df: str) -> list[float]:
    """All reasonable readings: two-sided and one-sided."""
    from scipy import stats
    stat = stat.lower()
    if stat == "t":
        d = float(df)
        two = 2 * stats.t.sf(abs(val), d)
        return [two, two / 2]
    if stat == "f":
        d1, d2 = (float(x) for x in df.split(","))
        return [stats.f.sf(val, d1, d2)]
    if stat == "chi2":
        if not df:
            raise ValueError("chi2 without df")
        return [stats.chi2.sf(val, float(df))]
    if stat == "z":
        two = 2 * stats.norm.sf(abs(val))
        return [two, two / 2]
    if stat == "r":
        d = float(df)
        if abs(val) >= 1:
            raise ValueError("|r|>=1")
        t = val * math.sqrt(d / (1 - val * val))
        two = 2 * stats.t.sf(abs(t), d)
        return [two, two / 2]
    raise ValueError(f"unknown statistic {stat}")


def check_test_stat(x: dict) -> dict:
    p = parse_p(x.get("p", ""))
    iv = interval(x.get("value", ""))
    stat = (x.get("stat_type") or "").lower().replace("χ2", "chi2").replace("χ²", "chi2")
    if stat in ("chi-square", "chisq", "chi square"):
        stat = "chi2"
    if not p or not iv or stat not in ("t", "f", "chi2", "z", "r"):
        return {"result": SKIP, "detail": "statistic, df or P not fully reported"}
    if stat in ("t", "f", "chi2", "r") and not x.get("df"):
        return {"result": SKIP, "detail": "degrees of freedom not reported"}
    try:
        lo_ps = _p_from_stat(stat, iv[1] if stat != "r" or iv[1] > 0 else iv[0], x.get("df", ""))
        hi_ps = _p_from_stat(stat, iv[0] if stat != "r" or iv[0] > 0 else iv[1], x.get("df", ""))
    except Exception as e:  # noqa: BLE001
        return {"result": SKIP, "detail": f"could not compute: {e}"}
    op, prange = p
    readings = []
    for name, a, b in zip(["two-sided", "one-sided"], lo_ps, hi_ps):
        comp = (min(a, b), max(a, b))
        ok = overlaps(comp, prange)
        readings.append({"reading": name, "computed_p_range": [round(comp[0], 6), round(comp[1], 6)], "match": ok})
    if readings[0]["match"]:
        return {"result": PASS, "detail": f"recomputed P {readings[0]['computed_p_range']} matches reported P{op}{x['p'].lstrip('=<>≤≥ ')}", "readings": readings}
    if any(r["match"] for r in readings):
        return {"result": AMBIGUOUS, "detail": "matches only as a one-sided test; the paper should state the test sidedness", "readings": readings}
    return {"result": INCONSISTENT, "detail": f"reported P {x['p']} cannot come from {stat}({x.get('df','')})={x['value']} under any reading (two- or one-sided), even allowing for rounding", "readings": readings}


RATIO = re.compile(r"^(or|hr|rr|irr|odds ratio|hazard ratio|relative risk|risk ratio|rate ratio)$", re.I)


def check_ci(x: dict) -> dict:
    est, lo, hi = (interval(x.get(k, "")) for k in ("value", "ci_low", "ci_high"))
    if not (est and lo and hi):
        return {"result": SKIP, "detail": "estimate or CI not fully reported"}
    if lo[0] > hi[1]:
        return {"result": AMBIGUOUS, "detail": "lower bound above upper bound (possible extraction or typesetting issue)"}
    if est[1] < lo[0] or est[0] > hi[1]:
        return {"result": INCONSISTENT, "detail": f"estimate {x['value']} lies outside its 95% CI {x['ci_low']}-{x['ci_high']}"}
    if RATIO.match(x.get("stat_type", "") or "") and lo[0] > 0:
        # Ratio CIs are symmetric on the log scale for Wald intervals. Exact/profile CIs need not be -> ambiguous only.
        mid_lo = (math.log(lo[0]) + math.log(hi[0])) / 2
        mid_hi = (math.log(lo[1]) + math.log(hi[1])) / 2
        if not overlaps((math.log(est[0]), math.log(est[1])), (mid_lo, mid_hi)):
            gm = math.exp((math.log(parse_num(x["ci_low"])) + math.log(parse_num(x["ci_high"]))) / 2)
            return {"result": AMBIGUOUS, "detail": f"ratio CI is not symmetric on the log scale (geometric midpoint {gm:.3g} vs estimate {x['value']}); fine for exact/profile CIs, otherwise a reporting error"}
    return {"result": PASS, "detail": "estimate lies inside its CI" + (" and CI is log-symmetric" if RATIO.match(x.get("stat_type", "") or "") else "")}


HEDGE = re.compile(r"(nearly|approximately|approx\.?|about|around|almost|roughly|~|≈|over|more than|less than|under|up to|>|<|at least|at most)\s*$", re.I)


def is_hedged(x: dict) -> bool:
    """'nearly 50% (9 of 19)': the authors signal an approximation, so rounding rules do not apply."""
    return bool(HEDGE.search(x.get("prefix", "") or "")) or bool(HEDGE.search((x.get("quote", "") or "").split(x.get("percent", "") or "\x00")[0]))


def check_proportion(x: dict) -> dict:
    k, n = parse_num(x.get("k", "")), parse_num(x.get("n", ""))
    pct = interval(x.get("percent", ""))
    if k is None or n is None or not pct or n == 0:
        return {"result": SKIP, "detail": "count, total or percentage missing"}
    if k > n:
        return {"result": AMBIGUOUS, "detail": f"count {k:g} larger than total {n:g} (may not be a proportion)"}
    comp = 100 * k / n
    if is_hedged(x):
        rep = parse_num(x["percent"])
        if abs(comp - rep) <= max(5.0, 0.15 * rep):
            return {"result": PASS, "detail": f"{k:g}/{n:g} = {comp:.3g}%, consistent with the approximate value stated ({x['percent']}%)"}
        return {"result": AMBIGUOUS, "detail": f"{k:g}/{n:g} = {comp:.3g}%, far from the approximate value stated ({x['percent']}%)"}
    if pct[0] <= comp <= pct[1]:
        return {"result": PASS, "detail": f"{k:g}/{n:g} = {comp:.3g}% matches reported {x['percent']}%"}
    # other readings: truncation instead of rounding
    dec = len(x["percent"].split(".")[1]) if "." in x["percent"] else 0
    trunc = math.floor(comp * 10 ** dec) / 10 ** dec
    if abs(trunc - parse_num(x["percent"])) < 1e-9:
        return {"result": AMBIGUOUS, "detail": f"{k:g}/{n:g} = {comp:.4g}%: reported {x['percent']}% only if truncated, not rounded"}
    return {"result": INCONSISTENT, "detail": f"{k:g}/{n:g} = {comp:.4g}%, which does not round to the reported {x['percent']}%"}


def grim(mean: str, n: str) -> dict:
    """GRIM (Brown & Heathers): can a mean of n integer values, rounded to the printed decimals, equal this value?
    Only informative when n < 10**decimals. A failure is reported as AMBIGUOUS (never a contradiction): it is
    impossible only if the data are single integer values, which the paper may not state."""
    m, nn = parse_num(mean), parse_num(n)
    if m is None or nn is None or nn <= 0 or nn != int(nn):
        return {"result": SKIP, "detail": "mean or n missing"}
    s = str(mean).strip()
    dec = len(s.split(".")[1]) if "." in s else 0
    nn = int(nn)
    if dec == 0 or nn >= 10 ** dec:
        return {"result": SKIP, "detail": "GRIM uninformative (n too large for the printed decimals)"}
    lo, hi = interval(s)
    for total in (math.floor(lo * nn), math.ceil(lo * nn), math.floor(hi * nn), math.ceil(hi * nn)):
        if lo - 1e-9 <= total / nn <= hi + 1e-9:
            return {"result": PASS, "detail": f"mean {mean} with n={nn} is possible (total {total})"}
    return {"result": AMBIGUOUS, "detail": f"GRIM: a mean of {mean} is impossible for n={nn} integer values "
                                          f"(no integer total gives it); possible only if the data are not single integers or n differs"}


def check_mean(x: dict) -> dict:
    if not x.get("integer_data"):
        return {"result": SKIP, "detail": "underlying data not known to be integers"}
    return grim(x.get("value", ""), x.get("n", ""))


def sample_size_checks(numbers: list[dict], plan: dict) -> list[dict]:
    """Different sample sizes reported as evidence for the SAME claim: a question, never a contradiction
    (subsets can legitimately differ)."""
    by_id = {x["id"]: x for x in numbers}
    out = []
    for cid, p in (plan or {}).items():
        ns = [by_id[i] for i in p.get("number_ids", []) if i in by_id and by_id[i].get("kind") == "sample_size"]
        vals = {}
        for x in ns:
            v = parse_num(x.get("n") or x.get("value") or "")
            if v is not None:
                vals.setdefault(v, x)
        if len(vals) >= 2:
            items = sorted(vals.items())
            desc = "; ".join(f"{v:g} (p.{x['page']})" for v, x in items)
            first = items[0][1]
            out.append({"number_id": first["id"], "check": "sample_size_consistency", "result": AMBIGUOUS,
                        "detail": f"different sample sizes are reported for {cid}: {desc}; the paper should explain the difference",
                        "quote": first["quote"], "doc": first["doc"], "page": first["page"],
                        "related_number_ids": [x["id"] for _, x in items]})
    return out


def run_checks(numbers: list[dict], plan: dict | None = None) -> list[dict]:
    out = []
    for x in numbers:
        kind = x.get("kind")
        try:
            if kind == "test_stat":
                r = check_test_stat(x)
                check = "p_from_statistic"
            elif kind == "estimate_ci":
                r = check_ci(x)
                check = "estimate_within_ci"
            elif kind == "proportion":
                r = check_proportion(x)
                check = "percent_vs_counts"
            elif kind == "mean_sd":
                r = check_mean(x)
                check = "grim"
            else:
                continue
        except Exception as e:  # noqa: BLE001
            r, check = {"result": SKIP, "detail": f"check error: {e}"}, kind
        if r["result"] == SKIP:
            continue
        out.append({"number_id": x["id"], "check": check, **r, "quote": x["quote"], "doc": x["doc"], "page": x["page"]})
    out += sample_size_checks(numbers, plan or {})
    for i, c in enumerate(out, 1):
        c["id"] = f"K{i}"
    return out
