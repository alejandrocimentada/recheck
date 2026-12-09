"""Directions and rankings ('A larger than B', 'X most, then Y, then Z'), decided in code from computed group values.

An order holds only if every step of it is larger than the paper's reporting precision and any uncertainty the paper
reports; a smaller step is 'too small to confirm the order'. A clearly reversed step is only a candidate: it becomes
a contradiction under the same independent-confirmation rule as a mismatching number. When the paper does not define
the quantity, every plausible definition the script tried must give the same order.
"""
from __future__ import annotations

import re

HOLDS, TOO_SMALL, REVERSED = "holds", "too_small", "reversed"
DEPENDS, NOT_COMPUTED = "depends_on_definition", "not_computed"

TOO_SMALL_NOTE = "difference too small to confirm the order"


def _num(x) -> float | None:
    try:
        return float(str(x).replace("−", "-").replace(",", ""))
    except (TypeError, ValueError):
        return None


def precision(printed: str) -> float | None:
    """0.01 for '-0.09', 0.1 for '46.6', 1 for '152'; None if nothing printed."""
    m = re.search(r"\d+(?:\.(\d+))?", printed or "")
    if not m:
        return None
    return 10.0 ** -(len(m.group(1)) if m.group(1) else 0)


def threshold(comp: dict, values: list[float]) -> tuple[float, str]:
    """The smallest step that counts: the paper's precision (1% of the largest value if it prints none) or its
    reported uncertainty, whichever is larger."""
    p = precision(comp.get("paper_precision", ""))
    why = f"reporting precision {p:g}" if p is not None else None
    if p is None:
        p = 0.01 * max(abs(v) for v in values)
        why = f"1% of the largest value ({p:.3g}; the paper prints no value of this quantity)"
    u = _num(re.sub(r"[^\d.\-−]", " ", comp.get("reported_uncertainty") or "").split()[0]) \
        if re.search(r"\d", comp.get("reported_uncertainty") or "") else None
    if u is not None and abs(u) > p:
        return abs(u), f"reported uncertainty {abs(u):g}"
    return p, why


def order_status(values: list[float], thr: float) -> str:
    """values in the claim's order (first expected largest)."""
    steps = [a - b for a, b in zip(values, values[1:])]
    if any(s < -thr for s in steps):
        return REVERSED
    if any(s <= thr for s in steps):
        return TOO_SMALL
    return HOLDS


def _group_values(groups: list[str], vals: dict) -> list[float] | None:
    low = {str(k).strip().lower(): v for k, v in (vals or {}).items()}
    out = []
    for g in groups:
        v = _num(low.get(g.strip().lower()))
        if v is None:
            return None
        out.append(v)
    return out


def evaluate(comp: dict, result: dict | None) -> dict:
    """Status of one comparison from the script's result item."""
    if not result:
        return {"status": NOT_COMPUTED, "detail": "the script gave no values for this comparison"}
    groups = comp["groups"]
    defs = {k: v for k, v in (result.get("definitions") or {}).items() if isinstance(v, dict)}
    readings = {k: _group_values(groups, v) for k, v in defs.items()} if len(defs) >= 2 else {}
    readings = {k: v for k, v in readings.items() if v}
    main = _group_values(groups, result.get("values") or {})
    if not readings and not main:
        return {"status": NOT_COMPUTED, "detail": "the script did not compute a value for every group"}
    if readings:
        per = {}
        for k, vals in readings.items():
            thr, why = threshold(comp, vals)
            per[k] = {"values": dict(zip(groups, vals)), "status": order_status(vals, thr), "threshold": thr, "why": why}
        statuses = {p["status"] for p in per.values()}
        if len(statuses) > 1:
            return {"status": DEPENDS, "per_definition": per,
                    "detail": "the order depends on how the quantity is defined: " +
                              "; ".join(f"{k}: {_fmt_vals(p['values'])} ({p['status'].replace('_', ' ')})" for k, p in per.items())}
        status = statuses.pop()
        first = next(iter(per.values()))
        return {"status": status, "values": first["values"], "threshold": first["threshold"], "per_definition": per,
                "detail": _detail(status, groups, first["values"], first["threshold"], first["why"])
                          + f"; same result under all {len(per)} definitions tried ({', '.join(per)})"}
    thr, why = threshold(comp, main)
    status = order_status(main, thr)
    return {"status": status, "values": dict(zip(groups, main)), "threshold": thr,
            "detail": _detail(status, groups, dict(zip(groups, main)), thr, why)}


def _fmt_vals(vals: dict) -> str:
    return " > ".join(f"{g} {v:.4g}" for g, v in vals.items())


def _detail(status: str, groups, vals: dict, thr: float, why: str) -> str:
    head = {HOLDS: "order holds", TOO_SMALL: TOO_SMALL_NOTE, REVERSED: "the data show a reversed order"}[status]
    return f"{head}: claimed {' > '.join(groups)}; computed {_fmt_vals(vals)}; smallest step that counts {thr:.3g} ({why})"


def overlaps(a: str, b: str) -> bool:
    """Two verbatim spans of the same quote refer to the same statement (one contains most of the other's words)."""
    wa = {w for w in re.findall(r"[a-z]+", (a or "").lower()) if len(w) > 2}
    wb = {w for w in re.findall(r"[a-z]+", (b or "").lower()) if len(w) > 2}
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.6
