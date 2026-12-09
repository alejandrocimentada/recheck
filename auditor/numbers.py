"""Step 3: extract reported numbers with their location.

Regex for standard statistical formats; the model extracts what regex misses. The quote gate applies to both.
"""
from __future__ import annotations

import re

from .llm import call_json
from .quotes import locate, quote_on_text
from .schemas import NumbersOut

NUM = r"-?\d+(?:\.\d+)?"
PVAL = r"(?:P|p)\s*(?:value)?\s*(=|<|>|≤|≥|less than)\s*(\d*\.?\d+(?:\s*[x×]\s*10\s*[-−]\s*\d+|[eE]-?\d+)?)"


def clean(s: str) -> str:
    s = s.replace("−", "-").replace("–", "-").replace("×", "x").replace(" ", " ").replace(" ", " ")
    s = s.replace("χ", "χ").replace("≤", "≤").replace("≥", "≥")
    s = re.sub(r"-\s*\n\s*(?=[a-z])", "", s)
    return re.sub(r"\s+", " ", s)


PATTERNS = [
    ("test_stat", "t", re.compile(r"\bt\s*\(\s*(?P<df>\d+(?:\.\d+)?)\s*\)\s*=\s*(?P<val>" + NUM + r")")),
    ("test_stat", "F", re.compile(r"\bF\s*\(\s*(?P<df>\d+\s*,\s*\d+(?:\.\d+)?)\s*\)\s*=\s*(?P<val>" + NUM + r")")),
    ("test_stat", "chi2", re.compile(r"(?:χ\s*2|χ²|chi[- ]?squared?)\s*(?:\(\s*(?:df\s*=\s*)?(?P<df>\d+)(?:\s*,\s*[Nn]\s*=\s*\d+)?\s*\))?\s*=\s*(?P<val>" + NUM + r")", re.I)),
    ("test_stat", "r", re.compile(r"\br\s*\(\s*(?P<df>\d+)\s*\)\s*=\s*(?P<val>-?\.?\d+(?:\.\d+)?)")),
    ("test_stat", "z", re.compile(r"\b[zZ]\s*=\s*(?P<val>" + NUM + r")")),
    ("estimate_ci", "ratio", re.compile(
        r"\b(?P<stat>OR|HR|RR|IRR|odds ratio|hazard ratio|relative risk|risk ratio|rate ratio)s?\b[^0-9]{0,15}(?P<val>\d+(?:\.\d+)?)"
        r"\s*[\(\[;,]\s*(?:95\s*%\s*(?:CI|confidence interval)[,:\s]*)?(?P<lo>\d+(?:\.\d+)?)\s*(?:-|to|,)\s*(?P<hi>\d+(?:\.\d+)?)", re.I)),
    ("estimate_ci", "generic", re.compile(
        r"(?P<val>" + NUM + r")\s*\(\s*95\s*%\s*(?:CI|confidence interval)[,:\s]*(?P<lo>" + NUM + r")\s*(?:-|to|,)\s*(?P<hi>" + NUM + r")\s*\)", re.I)),
    ("proportion", "pct", re.compile(
        r"(?P<k>\d[\d,]*)\s*(?:/|of|out of)\s*(?P<n>\d[\d,]*)(?:\s+[A-Za-z-]+){0,4}?\s*[\(\[]\s*(?P<pct>\d+(?:\.\d+)?)\s*%")),
    ("proportion", "pct", re.compile(r"(?P<pct>\d+(?:\.\d+)?)\s*%\s*[\(\[]\s*(?P<k>\d[\d,]*)\s*(?:/|of)\s*(?P<n>\d[\d,]*)\s*[\)\]]")),
]


def regex_numbers(ing: dict) -> list[dict]:
    found = []
    for d in ing["docs"]:
        for pg in d["pages"]:
            text = clean(pg["text"])
            for kind, stat, rx in PATTERNS:
                for m in rx.finditer(text):
                    g = m.groupdict()
                    tail = text[m.end(): m.end() + 70]
                    pm = re.search(PVAL, tail) if kind == "test_stat" else None
                    end = m.end() + (pm.end() if pm else 0)
                    quote = text[max(0, m.start()): end].strip()
                    item = {
                        "kind": kind, "stat_type": (g.get("stat") or stat), "value": g.get("val") or "",
                        "df": (g.get("df") or "").replace(" ", ""), "p": (pm.group(1) + pm.group(2)) if pm else "",
                        "ci_low": g.get("lo") or "", "ci_high": g.get("hi") or "",
                        "k": (g.get("k") or "").replace(",", ""), "n": (g.get("n") or "").replace(",", ""),
                        "percent": g.get("pct") or "", "quote": quote, "doc": d["doc"], "page": pg["page"],
                        "prefix": text[max(0, m.start() - 25): m.start()],
                        "source": "regex",
                    }
                    if kind == "test_stat" and not item["p"]:
                        continue  # a statistic without a P value gives nothing to check
                    found.append(item)
    # de-duplicate (generic CI pattern may re-match a ratio)
    seen, out = set(), []
    for x in found:
        key = (x["doc"], x["page"], x["value"], x["ci_low"], x["ci_high"], x["k"], x["n"], x["percent"], x["df"])
        if key in seen:
            continue
        seen.add(key)
        out.append(x)
    return out


PROMPT = """From the paper text below, extract the reported statistics that are EVIDENCE for these main claims
and that are written in non-standard formats or inside tables (the standard in-text ones are already extracted, listed below).
Only these kinds: test statistics with df and P; estimates with 95% CI; proportions given as count/total with a percentage;
means with SD and n; sample sizes. Max 40 items. Each quote must be copied verbatim from the text (a short exact span
containing the numbers) with its DOC and PAGE marker. Do not compute anything. Leave unknown fields empty.

MAIN CLAIMS:
{claims}

ALREADY EXTRACTED (do not repeat):
{already}

PAPER TEXT:
{text}
"""


async def extract_numbers(S: dict, ledger) -> None:
    from .ingest import paper_text
    ing = S["ing"]
    nums = regex_numbers(ing)
    rejected = 0
    if S.get("claims"):
        try:
            out: NumbersOut = await call_json(
                PROMPT.format(
                    claims="\n".join(f"{c['id']}: {c['text']}" for c in S["claims"]),
                    already="\n".join(f"- p.{x['page']}: {x['quote'][:80]}" for x in nums[:120]) or "(none)",
                    text=paper_text(ing, role="paper", max_chars=400_000),
                ),
                NumbersOut, step="3_numbers_fallback", ledger=ledger,
            )
            for n in out.numbers:
                loc = locate(n.quote, ing, n.doc, n.page)
                if not loc:
                    rejected += 1
                    continue
                d = n.model_dump()
                d.update(doc=loc["doc"], page=loc["page"], source="model")
                nums.append(d)
        except Exception as e:  # noqa: BLE001  (fallback is optional; regex results stand)
            S["failures"].append({"step": "3_numbers_fallback", "error": str(e)[:300]})
    for i, x in enumerate(nums, 1):
        x["id"] = f"N{i}"
    S["numbers"] = nums
    S["numbers_rejected_quotes"] = rejected
