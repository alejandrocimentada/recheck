"""Step 10: the dossier, exactly the 7 sections of the brief. Built from the records only.
The model writes only the summary and the questions; recommendation comes from fixed rules (verdict.py)."""
from __future__ import annotations

import json
import re

from .config import CANNOT, LABELS, MAX_APPLICATION_CLAIMS, MAX_CLAIMS, MODEL
from .inference import MAJOR_ITEMS


def _words_cap(s: str, n: int = 150) -> str:
    w = s.split()
    if len(w) <= n:
        return s.strip()
    cut = " ".join(w[:n])
    m = re.match(r"(.*[.!?])\s", cut + " ")
    return (m.group(1) if m else cut).strip()


# Neutral: we cannot tell a damaged file from a reader limitation, so neither side is blamed.
UNREADABLE_TEXT = "File could not be read in full (it may be truncated or damaged); cause not determined"


def _run_status(c: dict) -> str:
    if c.get("aligned") is False:
        return "not comparable"
    return "match" if c["match"] else "MISMATCH" if c["match"] is False else "n/a"


def cite(doc: str, page, quote: str = "", full: bool = False, where: str | None = None) -> str:
    """`doc` p.N "quote" (or `script` line N "code" for code). Unless full, a quote over 220 characters is cut at a
    sentence end when one falls in range, else at a word, and the cut is marked with the editorial "[...]"."""
    q = _dehyphen((quote or "").replace("\n", " ").strip())
    if len(q) > 220 and not full:
        ends = [e for e in _sentence_ends(q) if 60 <= e <= 220]
        q = q[:ends[-1]] + " [...]" if ends else q[:217].rsplit(" ", 1)[0] + " [...]"
    loc = where if where else f"p.{page}"
    return f"`{doc}` {loc}" + (f' "{q}"' if q else "")


_HYPHEN_BREAK = re.compile(r"\b([A-Za-z]+)- ([a-z]+)\b")


def _dehyphen(q: str) -> str:
    """Rejoin words split by a line-end hyphen in PDF text ("me- dian" -> "median"); a suspended hyphen before
    and/or/to ("pre- and post-") is kept. Display only: the stored quote is unchanged."""
    return _HYPHEN_BREAK.sub(lambda m: m.group(0) if m.group(2) in ("and", "or", "to", "nor") else m.group(1) + m.group(2), q)


def cite_x(x: dict, full: bool = False) -> str:
    """Cite a record that may point at a page of a document or at a line of a script (fetched ones with their URL)."""
    return cite(x["doc"], x.get("page"), x.get("quote", ""), full=full, where=x.get("where")) + _src(x)


def _configured_models() -> list[str]:
    from . import config
    if config.PROVIDER in ("anthropic", "claude-cli"):
        return [f"{config.PROVIDER}:{m}" for m in config.CLAUDE_CHAINS.values()]
    return [config.MODEL, config.CHEAP_MODEL]


def guard_model_text(S: dict) -> None:
    """Number guard (fixed rule): every number in model-written text must appear in its cited quote(s) or in a computed
    result. Sentences with untraced numbers are removed; removals are logged in records (number_guard_removed)."""
    from .numguard import paper_finder, pool, scrub
    finder = paper_finder(S["ing"])
    computed = [r.get("computed") for r in S.get("runs", [])] +                [(r.get("confirmed_by") or {}).get("computed") for r in S.get("runs", [])]
    check_text = " ".join(k.get("detail", "") for k in S.get("checks", []))
    removed = []
    claims = {c["id"]: c for c in S.get("claims", [])}
    points = {cid: inf.get("points", []) for cid, inf in (S.get("inference") or {}).items()}
    run_text = {cid: " ".join(f"{r.get('reported', '')} {r.get('reported_quote', '')}" for r in S.get("runs", []) if r["claim_id"] == cid)
                for cid in claims}
    for cid, pts in points.items():           # concerns: their own quote + computed results
        for p in pts:
            if p.get("explanation"):
                p["explanation"], gone, cites = scrub(p["explanation"], pool(p.get("quote", ""), check_text, computed=computed), finder)
                if cites:
                    p["extra_citations"] = cites
                removed += [{"where": f"concern {cid}/{p['item']}", "sentence": s} for s in gone]

    def claim_pool(cid):                       # the related claim's quotes (claim, concerns, recomputations)
        if cid in claims:
            texts = [claims[cid].get("quote", "")] + [p.get("quote", "") for p in points.get(cid, [])] + [run_text.get(cid, "")]
        else:
            texts = ([c.get("quote", "") for c in claims.values()] + [p.get("quote", "") for ps in points.values() for p in ps]
                     + list(run_text.values()) + [n.get("quote", "") for n in S.get("numbers", [])])   # all verified quotes
        return pool(*texts, check_text, computed=computed)
    qs = []
    for q in S.get("questions", []) or []:
        txt, gone, cites = scrub(q["question"], claim_pool(q.get("claim_id", "")), finder)
        if cites:
            q = dict(q, extra_citations=cites)
        removed += [{"where": f"question ({q.get('claim_id') or 'general'})", "sentence": s} for s in gone]
        if txt:
            qs.append(dict(q, question=txt))
    S["questions"] = qs
    if S.get("summary_draft"):                 # summary: any quote in the dossier + computed results
        S["summary_draft"], gone, cites = scrub(S["summary_draft"], claim_pool(""), finder)
        S["summary_citations"] = cites
        removed += [{"where": "summary", "sentence": s} for s in gone]
    S["number_guard_removed"] = removed


_ABBREV = re.compile(r"(?:\b(?:e\.g|i\.e|vs|al|Fig|Figs|approx|cf|etc|No|Ref|Eq|resp|ca)|\b[A-Z])\.$")


def _sentence_ends(t: str) -> list[int]:
    """End offsets of sentences: '.', '!' or '?' followed by a space or the end, not after an abbreviation
    (e.g., i.e., vs., et al., Fig., an initial) and not inside a number (70.4)."""
    return [m.end() for m in re.finditer(r"[.!?](?=\s|$)", t) if not _ABBREV.search(t[max(0, m.start() - 8):m.end()])]


def _first_sentence(t: str) -> str:
    t = " ".join((t or "").split())
    ends = _sentence_ends(t)
    return t[:ends[0]] if ends else t


def _short(text: str, n: int = 80) -> str:
    """A description's main phrase: the text before its first parenthesis, then its first sentence. Never cut
    mid-sentence (n is kept for callers; nothing is truncated)."""
    t = " ".join((text or "").split(" (")[0].split())
    return _first_sentence(t).rstrip(".")


def finalize_text(S: dict) -> None:
    """Summary comes from the claims call, questions from the inference call: no extra model call.
    Code adds questions for failed recomputations, which the inference call could not see."""
    if not S.get("claims"):
        S["summary"] = ("No review could be produced for this paper: the main claims could not be extracted "
                        "(see Data and code check for the failed steps). Nothing in this dossier is a judgment of the paper.")
        S["questions"] = []
        return
    S["summary"] = _words_cap(S.get("summary_draft") or " ".join(c["text"] for c in S["claims"]))
    qs = list(S.get("questions") or [])
    # A confirmed flag that is not a design flaw (e.g. overreach) becomes a question; it uses the verified sentence only.
    for cid, inf in (S.get("inference") or {}).items():
        for p in inf.get("points", []):
            c = p.get("confirmation") or {}
            if p.get("confirmed") and p["item"] not in MAJOR_ITEMS and c.get("sentence"):
                qs.insert(0, {"question": f"[{p['item'].replace('_', ' ')}] The paper states \"{c['sentence'][:300]}\" "
                                          f"(p.{c.get('page')}). Can you qualify the wording of claim {cid} or point to "
                                          f"the evidence that supports it as stated?", "claim_id": cid})
    # A reported statistic that no tried definition reproduces, while other values of the same claim do: ask which
    # test or formula produced it (the run is not comparable, so this is a question, never an accusation).
    undefined: dict[str, list] = {}
    for r in S.get("runs", []):
        fit = r.get("definition_fit") or {}
        if r["match"] is False and not r["aligned"] and r.get("pointer_verified") and fit.get("status") == "none":
            undefined.setdefault(r["claim_id"], []).append(r)
    for cid, rs in undefined.items():
        ok = [r for r in S.get("runs", []) if r["claim_id"] == cid and r["match"] is True and r["aligned"]]
        vals = " and ".join(f"{r['reported']} ({_short(r['description'])})" for r in rs[:3])
        tried = sorted({d for r in rs for d in (r.get("definition_fit") or {}).get("definitions", [])})
        repro = (f"The data in the folder reproduce {len(ok)} other value(s) of this claim, but n" if ok else "N")
        qs.insert(0, {"question": f"{repro}one of the readings we tried ({', '.join(tried).replace('_', ' ')}) reproduces "
                                  f"the reported {vals} (p.{rs[0]['page']}). Which test or formula, with which "
                                  f"sample size and correction, produced these values?", "claim_id": cid})
    for r in S.get("runs", []):
        if r["match"] is False and r["pointer_verified"] and r["aligned"]:
            qs.append({"question": f"Recomputing \"{r['description']}\" from `{r['file']}` gives {r['computed']}, "
                                   f"while the paper reports {r['reported']} (p.{r['page']}). Which subset or method produces the reported value?",
                       "claim_id": r["claim_id"]})
    if not qs:
        qs = [{"question": f"Can you provide data or code that would allow an independent check of: {c['text']}", "claim_id": c["id"]}
              for c in S["claims"] if any(v["claim_id"] == c["id"] and v["verdict"] == CANNOT for v in S.get("verdicts", []))][:5]
    S["questions"] = with_missing_input_questions(qs, S.get("problems", []))


def with_missing_input_questions(qs: list[dict], problems: list[dict]) -> list[dict]:
    """At most 10 questions; up to 3 ask for input files the code reads that nobody provides."""
    from .inputs import missing_input_questions
    mq = missing_input_questions(problems)[:3]
    return qs[: 10 - len(mq)] + mq


def missing_info(S: dict) -> list[str]:
    return [m["text"] for m in missing_items(S)]


def _ranges(ids: list[str]) -> str:
    """C1, C2, C3, C5 -> C1-C3, C5 (claim ids in claim order)."""
    nums = sorted({int(i[1:]) for i in ids if re.fullmatch(r"C\d+", i)})
    other = [i for i in ids if not re.fullmatch(r"C\d+", i)]
    out, start = [], None
    for k, n in enumerate(nums):
        if start is None:
            start = n
        if k + 1 == len(nums) or nums[k + 1] != n + 1:
            out.append(f"C{start}" if start == n else f"C{start}-C{n}")
            start = None
    return ", ".join(out + other)


MISSING_KIND_TEXT = {"no_data": "No data or code in the folder that tests {ids}",
                     "figure_only": "Supported only by a figure; the underlying values are not in the folder: {ids}"}


def group_missing(items: list[dict]) -> list[dict]:
    """5b grouped by kind: one line per kind listing the claims, then the folder-wide lines."""
    groups: dict[str, list] = {}
    rest = []
    for m in items:
        if m.get("claim_id") and m["kind"] in MISSING_KIND_TEXT:
            groups.setdefault(m["kind"], []).append(m["claim_id"])
        else:
            rest.append({"kind": m["kind"], "claims": [], "text": m["text"]})
    out = [{"kind": k, "claims": ids, "text": MISSING_KIND_TEXT[k].format(ids=_ranges(ids)) + "."}
           for k, ids in groups.items()]
    return out + rest


def missing_items(S: dict) -> list[dict]:
    """What the PAPER/FOLDER does not provide, derived from the same records as sections 3-4.
    Our own read/pipeline errors and the limits of our recomputation are never listed here
    (they belong to the Data and code check, and never become questions for the authors)."""
    out = []
    plan = S.get("plan") or {}
    for v in S.get("verdicts", []):
        if v["verdict"] != CANNOT:
            continue
        cid = v["claim_id"]
        c = next(c for c in S["claims"] if c["id"] == cid)
        p = plan.get(cid, {})
        if [r for r in S.get("runs", []) if r["claim_id"] == cid] or p.get("data_files"):
            continue   # the folder has data for it: what we could or could not recompute is in sections 3-4
        if p.get("figure_only"):
            out.append({"kind": "figure_only", "claim_id": cid, "text": f"{cid}: supported only by a figure; the "
                        f"underlying values are not in the folder (\"{c['text'][:100]}\")"})
        else:
            out.append({"kind": "no_data", "claim_id": cid,
                        "text": f"{cid}: no data or code in the folder that tests \"{c['text'][:120]}\""})
    if not any(e["kind"] == "code" for e in S["ing"]["inventory"]):
        out.append({"kind": "no_code_in_folder", "text": "No analysis code is provided in the folder."})
    if not any(e["kind"] == "data" for e in S["ing"]["inventory"]):
        out.append({"kind": "no_data_in_folder", "text": "No data files are provided in the folder."})
    return out


def build(S: dict, ledger_dict: dict) -> tuple[dict, str]:
    claims = {c["id"]: c for c in S.get("claims", [])}
    checks = {k["id"]: k for k in S.get("checks", [])}
    runs = {r["target_id"]: r for r in S.get("runs", [])}
    src = {e["path"]: e["source_url"] for e in S["ing"].get("inventory", []) if e.get("fetched")}
    for r in list(runs.values()) + list(S.get("comparison_runs") or []):
        if r.get("file") in src:
            r["source_url"] = src[r["file"]]
    dj = {
        "paper_id": S["paper_id"], "title": S.get("title"), "model": ", ".join(dict.fromkeys(_configured_models())),
        "summary": S.get("summary", ""), "summary_citations": S.get("summary_citations", []),
        "main_claims": [{k: c[k] for k in ("id", "text", "quote", "doc", "page", "section", "conditions", "importance")} for c in claims.values()],
        "evidence_check": [], "data_and_code_check": {}, "reporting_gaps": [], "missing_information": missing_info(S),
        "missing_information_grouped": group_missing(missing_items(S)),
        "questions_for_authors": S.get("questions", []), "recommendation": S.get("recommendation"),
        "ledger": ledger_dict,
    }
    for v in S.get("verdicts", []):
        c = claims[v["claim_id"]]
        cites = [{"type": "claim", "doc": c["doc"], "page": c["page"], "quote": c["quote"]}]
        for kid in v["check_ids"]:
            k = checks[kid]
            cites.append({"type": "consistency_check", "id": kid, "result": k["result"], "detail": k["detail"],
                          "doc": k["doc"], "page": k["page"], "quote": k["quote"]})
        for tid in v["run_ids"]:
            r = runs[tid]
            cites.append({"type": "recomputation", "id": tid, "match": r["match"], "aligned": r["aligned"], "detail": r["detail"],
                          "file": r["file"], "source_url": r.get("source_url"), "table": r["table"], "columns": r["columns"], "filter": r["filter"],
                          "doc": r["doc"], "page": r["page"], "quote": r["reported_quote"]})
        comps = {x["comparison_id"]: x for x in S.get("comparison_runs", [])}
        for did in v.get("comparison_ids", []):
            x = comps[did]
            cites.append({"type": "comparison", "id": did, "status": x["status"], "aligned": x["aligned"],
                          "detail": x["detail"] if x["aligned"] else "; ".join(x.get("alignment_issues") or []) or x["detail"],
                          "file": x["file"], "source_url": x.get("source_url"), "table": x["table"], "columns": x["columns"], "filter": x["filter"],
                          "doc": x["doc"], "page": x["page"], "quote": x["quote"]})
        inf = (S.get("inference") or {}).get(v["claim_id"], {})
        for p in inf.get("points", []):
            if p["status"] in ("concern", "serious") and p.get("quote_verified") and p.get("explanation"):
                cites.append({"type": "inference", "item": p["item"], "status": p["status"],
                              **({"confirmed": p.get("confirmed", False), "confirmation": p.get("confirmation")}
                                 if p["status"] == "serious" else {}),
                              "detail": p["explanation"],
                              "doc": p["doc"], "page": p["page"], "quote": p["quote"],
                              "extra_citations": p.get("extra_citations", [])})
        for ch in (S.get("errata") or {}).get("changes", []):
            if v["claim_id"] in ch["claim_ids"]:
                was = f" from \"{ch['original']}\"" if ch["original"] else ""
                cites.append({"type": "erratum", "detail": f"changes {ch['location_in_paper']}{was} to \"{ch['corrected']}\"",
                              "doc": ch["doc"], "page": ch["page"], "quote": ch["quote"]})
        fig = (S.get("figures") or {}).get(v["claim_id"])
        if fig:
            cites.append({"type": "figure", "doc": fig["doc"], "page": fig["page"], "figures": fig["figure_refs"],
                          "supports": fig["supports"], "detail": fig["observation"]})
        dj["evidence_check"].append({**v, "citations": cites})

    dcc = dj["data_and_code_check"]
    # a value only counts as a match or a mismatch when it is comparable with the paper's (aligned)
    dcc["verified"] = [r for r in runs.values() if r["match"] is True and r["aligned"]]
    dcc["failed"] = [r for r in runs.values() if r["match"] is False and r["aligned"]]
    dcc["not_comparable"] = [r for r in runs.values() if r["match"] is None or not r["aligned"]]
    dcc["comparisons"] = S.get("comparison_runs", [])
    dcc["could_not_run"] = []
    if S.get("repro_note"):
        dcc["could_not_run"].append(S["repro_note"])
    for e in S["ing"]["inventory"]:
        prof = e.get("profile") or {}
        if prof.get("unreadable"):
            dcc["could_not_run"].append(f"`{e['path']}`: {prof['unreadable']} (a limit of this system)")
        if prof.get("error"):
            dcc["could_not_run"].append(f"`{e['path']}`: {UNREADABLE_TEXT} ({prof['error']})")
        for se in prof.get("sheet_errors", []):
            dcc["could_not_run"].append(f"`{e['path']}` sheet {se}: {UNREADABLE_TEXT}")
    dcc["author_code_runs"] = S.get("author_code_runs", [])
    ran = {r["file"] for r in dcc["author_code_runs"]}
    for r in dcc["author_code_runs"]:
        if r.get("returncode") != 0:
            err = f" (stderr: {r['stderr_tail'][-200:]!r})" if r.get("stderr_tail") else ""
            dcc["could_not_run"].append(f"`{r['file']}`: {r.get('status')}{err}")
    for cf in S.get("code_files", []):
        if cf not in ran:
            dcc["could_not_run"].append(f"`{cf}`: not run (not an entry point, or over the 4-script limit)")
    if S.get("fetched_code_not_run"):
        dcc["could_not_run"].append(f"{S['fetched_code_not_run']} downloaded code files: not executed (code downloaded from "
                                    "the internet is not run automatically; set AUDITOR_RUN_FETCHED_CODE=1 to run it)")
    dcc["consistency_checks"] = {r: sum(k["result"] == r for k in checks.values()) for r in ("pass", "inconsistent", "ambiguous")}
    dcc["inputs_unchanged"] = S.get("inputs_unchanged", True)
    dcc["excluded_documents"] = S["ing"].get("excluded", [])
    dcc["ocr_pages"] = S.get("ocr_pages", [])
    dcc["pipeline_failures"] = S.get("failures", [])
    dcc["claims_dropped_unverified_quote"] = S.get("claims_dropped", [])
    dcc["claims_over_limit"] = S.get("claims_over_limit", [])
    fx = S.get("fetch") or {}
    dcc["fetch_enabled"] = fx.get("enabled", False)
    kinds = {e["path"]: e["kind"] for e in S["ing"].get("inventory", []) if e.get("fetched")}
    dcc["cited_resources"] = []
    for r in fx.get("resources", []):
        x = {k: r.get(k) for k in ("kind", "id", "status", "cited_in", "doc", "page", "quote", "files", "notes")}
        for f in x.get("files") or []:
            f["file_kind"] = kinds.get(f["path"], "other")
        dcc["cited_resources"].append(x)
    link_concerns(dj, S.get("problems", []))
    return dj, render_md(dj)


# Concise Markdown, selected by fixed rules (never by the model); dossier.json keeps everything.
MAX_5A = 10               # documented problems shown in 5a (data problems and corrections are never hidden)
MAX_CLAIM_CONCERNS = 2    # concerns shown per claim in section 3
RANK_LABEL = ("data problem found by code", "correction", "serious flag", "overreach on a core claim", "other concern")


def problem_rank(p: dict, core: set) -> int:
    """0 data problems found by code (mismatch, files disagree, inconsistent numbers, missing input files),
    1 corrections, 2 serious flags (confirmed or not), 3 overreach on a core claim, 4 everything else."""
    t, sev = p.get("type"), p.get("severity", "")
    if t in ("data", "data_inconsistency", "missing_input") or (t == "numbers" and sev == "error"):
        return 0
    if t == "erratum":
        return 1
    if t in ("inference", "overreach") and sev != "concern":
        return 2
    if t == "overreach" and core & set(p.get("claims") or []):
        return 3
    return 4


def link_concerns(dj: dict, problems: list[dict]) -> None:
    """Order the documented problems by priority and number them P1..; 5a shows the first ones. Each concern cited
    in section 3 gets the number of its problem (same checklist item and source passage) and its priority."""
    from .verdict import concern_key
    core = {c["id"] for c in dj.get("main_claims", []) if c.get("importance") == "core"}
    order = sorted(range(len(problems)), key=lambda i: (problem_rank(problems[i], core),
                                                         not core & set(problems[i].get("claims") or []),
                                                         -len(problems[i].get("claims") or []), i))
    dj["reporting_gaps"] = [{**problems[i], "id": f"P{n}", "priority": problem_rank(problems[i], core),
                             "priority_label": RANK_LABEL[problem_rank(problems[i], core)]}
                            for n, i in enumerate(order, 1)]
    shown = 0
    for g in dj["reporting_gaps"]:
        g["shown_in_md"] = g["priority"] <= 1 or shown < MAX_5A
        shown += g["shown_in_md"]
    by_key = {g["quote_key"]: g for g in dj["reporting_gaps"] if g.get("quote_key")}
    for e in dj["evidence_check"]:
        for c in e["citations"]:
            if c["type"] == "inference":
                g = by_key.get(concern_key(c["item"], c["quote"]))
                if g:
                    c["problem_ref"], c["priority"], c["shown_in_md"] = g["id"], g["priority"], g["shown_in_md"]


def _also(cites, full: bool = False) -> str:
    """Extra citations: numbers the guard found elsewhere in the paper, or further scripts reading the same file."""
    if not cites:
        return ""
    return " Also: " + "; ".join(cite_x(c, full=full) for c in cites)


def _run_line(r: dict) -> str:
    """One recomputation: short target name, result, data citation (file, table, filter) and the page reported."""
    return (f"- {r['target_id']} {_short(r['description'], 70)}: {_round_text(r['detail'])}. `{r['file']}`{_src(r)} › {r['table']} "
            f"({_short(r['filter'] or '', 50)}); reported at {cite(r['doc'], r['page'])}")


def _claims(p: dict) -> str:
    return f"; {', '.join(p['claims'])}" if p.get("claims") else ""


def _pnum(c: dict) -> int:
    return int(c.get("problem_ref", "P9999")[1:])


def _gist(text: str, n: int = 110) -> str:
    """One complete sentence of an explanation: the first one, never cut (the full text is in dossier.json).
    n is kept for callers; a sentence is never truncated."""
    s = _first_sentence(text)
    return s if not s or s[-1] in ".!?" else s + "."


def _src(x: dict) -> str:
    """Fetched files are cited with the URL they were downloaded from."""
    return f" (downloaded from {x['source_url']})" if x.get("source_url") else ""


# ---------------------------------------------------------------- plain words for the Markdown (display only)

TIER_PLAIN = {1: "recomputed from raw data", 2: "recomputed from summary tables", 3: "internal consistency only",
              4: "text or figure only"}
ITEM_PLAIN = {"design_population": "study population", "multiple_comparisons": "multiple comparisons",
              "independent_validation": "no independent validation", "confounding": "possible confounding",
              "effect_size_vs_significance": "effect size", "sample_independence": "sample independence",
              "overreach": "overreach"}
ISSUE_PLAIN = {"design_population": "study population differs from the claimed use",
               "multiple_comparisons": "many comparisons without correction",
               "independent_validation": "no independent validation",
               "confounding": "possible confounding",
               "effect_size_vs_significance": "headline number hides variation",
               "sample_independence": "samples may not be independent",
               "overreach": "worded more strongly than the evidence"}
SEVERITY_PLAIN = {"concern": "Concern", "concern (serious flag not confirmed)": "Serious flag, not confirmed",
                  "concern (confirmed)": "Confirmed concern", "serious": "Confirmed serious flaw",
                  "reporting": "Reporting gap", "error": "Error", "serious (data integrity)": "Data integrity problem",
                  "corrected by the authors/publisher": "Corrected by the authors/publisher"}
TYPE_PLAIN = {"missing_input": "missing input file", "data": "recomputed value does not match",
              "data_inconsistency": "data files disagree", "numbers": "reported numbers", "erratum": "correction"}


def _num(v) -> str:
    """A computed value for reading: 2 decimals (trailing zeros dropped); tiny values keep 2 significant digits.
    Exact values stay in dossier.json."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return str(v)
    if v != 0 and abs(v) < 0.01:
        return f"{v:.2g}"
    s = f"{v:.2f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


_LONG_DEC = re.compile(r"(?<![\w.])(-?\d+\.\d{3,})(?![\d.]*\d)")


def _round_text(s: str) -> str:
    """Round numbers with 3+ decimals in code-written text (never in quotes from the paper)."""
    return _LONG_DEC.sub(lambda m: _num(float(m.group(1))), s or "")


def _value(r: dict) -> str:
    """Computed value with the reported value's unit (a percentage stays a percentage)."""
    v = _num(r.get("computed"))
    return v + "%" if "%" in str(r.get("reported", "")) and not v.endswith("%") else v


_PAGES = re.compile(r"\b(pages?|first pages|full text|available text|excerpt)\b", re.I)
_AVAIL = re.compile(r"\b(available|provided|includes?|included|missing|supplied|only|truncated)\b", re.I)


def _summary_text(s: str) -> str:
    """The summary without sentences about which pages or parts of the text were available."""
    t = " ".join((s or "").split())
    out, start = [], 0
    for e in _sentence_ends(t) + [len(t)]:
        sent = t[start:e].strip()
        start = e
        if sent and not (_PAGES.search(sent) and _AVAIL.search(sent)):
            out.append(sent)
    return " ".join(out)


def _runs_by_id(d: dict) -> dict:
    dcc = d["data_and_code_check"]
    return {r["target_id"]: r for k in ("verified", "failed", "not_comparable") for r in dcc.get(k, [])}


def _evidence_words(e: dict, runs: dict, figure_only: set = frozenset()) -> str:
    """Section 3 table: what the evidence is, in plain words."""
    ids = [c["id"] for c in e["citations"] if c["type"] == "recomputation"]
    rs = [runs[i] for i in ids if i in runs]
    ok = [r for r in rs if r["match"] is True and r["aligned"]]
    bad = [r for r in rs if r["match"] is False and r["aligned"]]
    tables = lambda xs: ", ".join(dict.fromkeys(r["table"] for r in xs))
    if bad:
        return (f"recomputed {_value(bad[0])} from {tables(bad)}; the paper reports {bad[0]['reported']}")
    if ok:
        vals = " and ".join(_value(r) for r in ok[:2]) + (f" (+{len(ok) - 2} more)" if len(ok) > 2 else "")
        return f"recomputed {vals} from {tables(ok)}"
    if rs:
        return f"recomputed from {tables(rs)}, but not comparable with the paper's figures"
    ctx = [runs[i] for i in e.get("context_run_ids") or [] if i in runs]
    if ctx:
        return f"related value recomputed ({_value(ctx[0])} from {ctx[0]['table']}); the claim states no number to check"
    if any(c["type"] == "consistency_check" for c in e["citations"]):
        return "internal consistency check only"
    if e["claim_id"] in figure_only:
        return "supported only by a figure; the underlying values are not in the folder"
    if any(c["type"] == "figure" for c in e["citations"]):
        return "figure only"
    return "nothing in the folder tests it"


_CLAUSE_CUT = re.compile(r";|:\s| - | — |, so |, which |, but |, while ")


def _clause(text: str) -> str:
    """The main clause of a concern's first sentence (cut at ';', ', so', ', which'... only when what remains is
    still a phrase of at least 25 characters); never cut mid-clause."""
    s = _first_sentence(text).rstrip(".")
    m = _CLAUSE_CUT.search(s)
    return s[:m.start()].rstrip(" ,") if m and m.start() >= 25 else s


def _key_issue(e: dict, runs: dict, used: set | None = None) -> str:
    """Section 3 table: the most specific concern on the claim. A data problem found by code comes first; then
    serious flags, then other checklist concerns; overreach ("worded more strongly than the evidence") only when
    the claim has no other concern. A concern already shown on an earlier row is skipped when another exists."""
    used = used if used is not None else set()
    rs = [runs.get(c["id"]) for c in e["citations"] if c["type"] == "recomputation"]
    if any(r and r["match"] is False and r["aligned"] for r in rs):
        return "recomputed value does not match"
    if e.get("data_integrity"):
        return "data files disagree"
    inf = [c for c in e["citations"] if c["type"] == "inference"]
    if not inf:
        return "none found"
    ranked = sorted(inf, key=lambda c: (c["item"] == "overreach", c.get("priority", 9) != 2, _pnum(c)))
    fresh = [c for c in ranked if c.get("problem_ref") not in used]
    pick = (fresh or ranked)[0]
    used.add(pick.get("problem_ref"))
    return ISSUE_PLAIN["overreach"] if pick["item"] == "overreach" else _clause(pick["detail"])


STEP_PLAIN = {"0_ingest": "Reading the folder", "0_ocr": "Text recognition of scanned pages",
              "0b_fetch": "Fetching the cited data", "1_claims": "Claim extraction", "1_claims_retry": "Claim extraction",
              "1b_errata": "Reading the corrections", "3_5_analysis": "Linking claims to evidence",
              "4_checks": "Consistency checks", "6_reproduce": "Recomputation", "7_inference": "The inference checklist",
              "7_confirm_flaw": "Flaw confirmation", "8_figures": "Figure reading", "8b_number_guard": "The number guard",
              "9_verdict": "Verdicts", "10_text": "Summary and questions", "10_dossier": "Writing the dossier"}


def _step_plain(step: str) -> str:
    return STEP_PLAIN.get(step, step.split("_", 1)[-1].replace("_", " ").capitalize())


def _failure_plain(f: dict) -> str:
    """The error without the internal exception and step names (the full text is in dossier.json)."""
    err = re.sub(r"^\w+(Error|Reached|Exception)?: ", "", f.get("error", ""))
    return re.sub(rf"^{re.escape(f.get('step', ''))}: ", "", err)


def _cell(s: str) -> str:
    return (s or "").replace("|", "/").replace("\n", " ")


def _recommendation_sentence(d: dict) -> str:
    """One plain sentence explaining the recommendation, from the same verdicts and rule (nothing new decided)."""
    r = d.get("recommendation") or {}
    rec, rule = r.get("recommendation", ""), r.get("rule", "")
    core = {c["id"] for c in d["main_claims"] if c.get("importance") == "core"} or {c["id"] for c in d["main_claims"]}
    vs = [e for e in d["evidence_check"] if e["claim_id"] in core]
    n, ver = len(vs), sum(e["verdict"] == "verified" for e in vs)
    con, can = sum(e["verdict"] == "contradicted" for e in vs), sum(e["verdict"] == "cannot" for e in vs)
    counts = (f"{ver} of {n} core claims were verified from the folder's data, {con} contradicted and {can} could "
              f"not be assessed")
    if rec == "Reject":
        head = f"At least half of the core claims are contradicted by the folder's data: {counts}."
    elif rec == "Major revision":
        why = ("a core claim is contradicted by the data" if con else
               "a serious design flaw on a core claim was confirmed" if "serious design flaw" in rule else
               "the data files disagree with each other on a core claim's numbers")
        head = f"Major revision because {why}; {counts}."
    elif rec == "Accept":
        head = f"Every core claim was verified from the folder's data and no problem was documented ({counts})."
    elif rec.startswith("Not determined"):
        return "No recommendation: the main claims could not be extracted, so nothing could be assessed."
    else:
        head = (f"No core claim is contradicted, but not everything holds up as written: {counts}, and the "
                f"documented concerns in section 5 should be addressed.")
    low = []
    if "overreach" in rule:
        low.append("a core claim is worded more strongly than its evidence")
    if "serious flag" in rule:
        low.append("a serious concern on a core claim could not be confirmed")
    if "pipeline step failed" in rule:
        low.append("one step of this review did not run")
    if "none of the" in rule:
        low.append("no core claim could be assessed from the folder")
    conf = r.get("confidence", "")
    tail = f" Confidence is {conf.lower()} because " + "; ".join(low) + "." if low else f" Confidence: {conf.lower()}."
    return head + tail


def render_md(d: dict) -> str:
    lg = d.get("ledger") or {}
    L = []
    if lg.get("provider", "gemini").startswith("claude-cli"):
        L += [f"> **DEV RUN ({lg['provider']}, Claude Code on a subscription):** same model as the default configuration, "
              "but time and cost here are not measurements of the product (they come from the Anthropic API path).", ""]
    elif not lg.get("measurement_valid", True):
        L += ["> **Development run (answer cache used):** time and cost below are not valid measurements.", ""]
    models = ", ".join(sorted((lg.get("calls_by_model") or {}).keys())) or d["model"]
    L += [f"# Review dossier: {d['paper_id']}", "", f"**Title:** {d.get('title') or 'unknown'}  ", f"**Models used:** {models}", ""]
    L += ["## 1. Summary", "", _summary_text(d["summary"]) or "_not available_", ""]
    L += ["## 2. Main claims", ""]
    for c in d["main_claims"]:
        L.append(f"{c['id'][1:]}. **[{c['id']}]** {c['text']} _({c['importance']}; {c['section']}, {cite(c['doc'], c['page'])})_")
    L += ["", "## 3. Evidence check", ""]
    runs_by = _runs_by_id(d)
    claim_text = {c["id"]: c["text"] for c in d["main_claims"]}
    fig_only = {i for g in d.get("missing_information_grouped") or [] if g["kind"] == "figure_only" for i in g["claims"]}
    L += ["| Claim | Verdict | Evidence | Key issue |", "|---|---|---|---|"]
    used_issues: set = set()
    for e in d["evidence_check"]:
        L.append(f"| **{e['claim_id']}** {_cell(_first_sentence(claim_text.get(e['claim_id'], '')))} | {e['label']} | "
                 f"{_cell(_evidence_words(e, runs_by, fig_only))} | {_cell(_key_issue(e, runs_by, used_issues))} |")
    L.append("")
    for e in d["evidence_check"]:
        L.append(f"### {e['claim_id']}: {e['label']} ({TIER_PLAIN.get(e['tier'], e['tier_label'])}; confidence {e['confidence'].lower()})")
        L.append(f"- **Checked:** {e['checked']}.")
        if e["reasons"]:
            L.append(f"- **Why:** {e['reasons'][0].rstrip('.;')}.")
        cs = e["citations"]
        for c in cs:
            if c["type"] == "claim":
                L.append(f"- **Claim:** {cite(c['doc'], c['page'], c['quote'], full=True)}")
        for c in cs:
            if c["type"] == "recomputation":
                r = runs_by.get(c["id"], {})
                what = _short(r.get("description", c["id"])).rstrip(".")
                res = ("matches" if c["match"] and c["aligned"] else "does NOT match" if c["match"] is False and c["aligned"]
                       else "not comparable (see section 4)")
                L.append(f"- **Recomputed:** {what} = {_value(r) if r else '?'} from {c['table']} "
                         f"(paper: {r.get('reported', '?')}), {res} [{c['id']}].")
            elif c["type"] == "comparison":
                status = c["status"].replace("_", " ") if c["aligned"] else "not comparable"
                L.append(f"- **Direction or ranking:** {status} in {c['table']} [{c['id']}].")
        for c in cs:
            if c["type"] == "consistency_check":
                L.append(f"- **Consistency check on the reported numbers:** {c['result']} (`{c['doc']}` p.{c['page']}) [{c['id']}].")
        for c in cs:
            if c["type"] == "erratum":
                L.append(f"- **Corrected by the authors/publisher:** the correction {c['detail']}. Source: {cite(c['doc'], c['page'], c['quote'])}")
            elif c["type"] == "figure":
                L.append(f"- **Figure** ({', '.join(c['figures'])}, `{c['doc']}` p.{c['page']}, read visually): "
                         f"supports the claim: {c['supports']}.")
        inf = sorted((c for c in cs if c["type"] == "inference"), key=lambda c: (c.get("priority", 9), _pnum(c)))
        for c in inf[:MAX_CLAIM_CONCERNS]:
            label = "Serious concern" if c["status"] == "serious" else "Concern"
            ref = c.get("problem_ref", "")
            ref = f" [{ref}]" if c.get("shown_in_md") else f" [{ref}, in dossier.json]" if ref else ""
            L.append(f"- **{label}, {ITEM_PLAIN.get(c['item'], c['item'].replace('_', ' '))}** (`{c['doc']}` p.{c['page']}): "
                     f"{_gist(c['detail'])}{ref}")
        if len(inf) > MAX_CLAIM_CONCERNS:
            k = len(inf) - MAX_CLAIM_CONCERNS
            L.append(f"- {k} more concern{'s' if k > 1 else ''} on this claim {'are' if k > 1 else 'is'} listed in dossier.json.")
        L.append("")
    dcc = d["data_and_code_check"]
    L += ["## 4. Data and code check", ""]
    L.append("**Verified (recomputed, matches):**")
    L += [_run_line(r) for r in dcc["verified"]] or ["- none"]
    L.append("\n**Failed (recomputed, does not match):**")
    L += [_run_line(r) for r in dcc["failed"]] or ["- none"]
    if dcc.get("author_code_runs"):
        L.append("\n**Authors' code executed (on a copy of the folder):**")
        L += [f"- `{r['file']}`: {r.get('status')}; outputs: {', '.join(r['outputs'][:8]) or 'stdout only'}"
              for r in dcc["author_code_runs"]]
    if dcc.get("cited_resources"):
        L.append("\n**Data and code cited by the paper (downloaded only from public data/code repositories):**")
        readme_only = [r for r in dcc["cited_resources"] if r.get("cited_in") == "readme" and not r.get("files")]
        if readme_only:
            L.append(f"- {len(readme_only)} resource(s) cited only in the README, not used (only what the paper cites): "
                     + ", ".join(f"{r['kind']} `{_short(r['id'], 50)}`" for r in readme_only))
        for r in dcc["cited_resources"]:
            if r in readme_only:
                continue
            where = cite(r["doc"], r["page"]) if r.get("page") else "README"
            got = ""
            if r.get("files"):
                from collections import Counter
                n = Counter(f.get("file_kind", "other") for f in r["files"])
                shown = [f for f in r["files"] if f.get("file_kind") in ("data", "code")][:4]
                got = (f"; {len(r['files'])} files ({', '.join(f'{v} {k}' for k, v in n.most_common())})"
                       + (f", e.g. {', '.join('`' + f['path'].split('/')[-1] + '`' for f in shown)}" if shown else ""))
            more = (f" ({'; '.join(r['notes'][:2])}" + (f"; {len(r['notes']) - 2} more in dossier.json" if len(r["notes"]) > 2 else "")
                    + ")") if r.get("notes") else ""
            L.append(f"- {r['kind']} `{r['id']}` (cited at {where}): {r.get('status') or 'not fetched (fetch disabled)'}{got}{more}")
    if dcc.get("comparisons"):
        L.append("\n**Directions and rankings (computed group values; decided in code):**")
        for x in dcc["comparisons"]:
            status = x["status"].replace("_", " ") if x["aligned"] else "not comparable"
            why = "" if x["aligned"] else " Not comparable: " + "; ".join(x.get("alignment_issues") or [])
            L.append(f"- {x['comparison_id']} ({status}): {_round_text(_gist(x['detail'], 140))}{(' ' + _round_text(_gist(why, 140))) if why else ''} "
                     f"`{x['file']}`{_src(x)} › {x['table']} ({_short(x['filter'] or '', 50)})")
    if dcc.get("not_comparable"):
        L.append("\n**Recomputed but not comparable (limits of this check, not findings about the paper):**")
        for r in dcc["not_comparable"]:
            why = "; ".join(r.get("alignment_issues") or []) or r.get("detail", "")
            L.append(f"- {r['target_id']} {_short(r['description'], 70)}: computed {_value(r)} vs reported "
                     f"{r['reported']}: {_round_text(_gist(why, 120))} (`{r['file']}`; reported at `{r['doc']}` p.{r['page']})")
    L.append("\n**Could not run / not checkable:**")
    L += [f"- {x}" for x in dcc["could_not_run"]] or ["- none"]
    cc = dcc["consistency_checks"]
    L.append(f"\n**Internal consistency checks on reported numbers:** {cc['pass']} pass, {cc['inconsistent']} inconsistent, {cc['ambiguous']} ambiguous.")
    L.append(f"\n**Inputs unchanged after all runs (SHA-256):** {'yes' if dcc['inputs_unchanged'] else 'NO'}")
    if dcc["excluded_documents"]:
        L.append("\n**Documents excluded from evidence (competition rule 5b):** " + "; ".join(f"`{x['path']}`" for x in dcc["excluded_documents"]))
    if dcc["pipeline_failures"]:
        L.append("\n**Pipeline step failures (the review continued without them):**")
        L += [f"- {_step_plain(f['step'])} did not run: {_failure_plain(f)}" for f in dcc["pipeline_failures"]]
    if dcc["claims_dropped_unverified_quote"]:
        L.append(f"\n**Claims dropped because their quote could not be verified verbatim:** {len(dcc['claims_dropped_unverified_quote'])}")
    if dcc.get("claims_over_limit"):
        L.append(f"\n**Claims not reviewed (over the claim limit: {MAX_CLAIMS} findings + {MAX_APPLICATION_CLAIMS} application claims):**")
        L += [f"- ({c['kind']}, {c.get('importance') or '?'}) {c['text']}" for c in dcc["claims_over_limit"]]
    L += ["", "## 5. Reporting gaps and missing information", "", "### 5a. Documented problems", ""]
    shown = [p for p in d["reporting_gaps"] if p.get("shown_in_md", True)]
    L += [f"- **{SEVERITY_PLAIN.get(p['severity'], p['severity'].capitalize())}, "
          f"{ITEM_PLAIN.get(p.get('item'), TYPE_PLAIN.get(p['type'], p['type'].replace('_', ' ')))}** "
          f"({_claims(p).lstrip('; ') or 'whole paper'}) [{p.get('id', '')}]: "
          f"{_gist(p.get('explanation') or p['text'], 200)} Source: {cite_x(p, full=True)}"
          for p in shown] or ["- none found"]
    if len(shown) < len(d["reporting_gaps"]):
        L.append(f"- {len(d['reporting_gaps']) - len(shown)} more minor concerns in dossier.json.")
    L += ["", "### 5b. Missing information", ""]
    if "missing_information_grouped" in d:
        L += [f"- {m['text']}" for m in d["missing_information_grouped"]] or ["- none"]
    else:
        L += [f"- {m}" for m in d["missing_information"]] or ["- none"]
    L += ["", "## 6. Questions for the authors", ""]
    L += [f"{i}. {q['question']}" + (f" _({q['claim_id']})_" if q.get("claim_id") else "")
          + (f" Source: {cite_x(q['citation'])}" if q.get("citation") else "")
          for i, q in enumerate(d["questions_for_authors"], 1)] or ["- none"]
    r = d["recommendation"] or {}
    lowered = [w for k, w in (("overreach", "overreach on a core claim"), ("serious flag", "unconfirmed serious flag"),
                              ("pipeline step failed", "a review step that did not run")) if k in r.get("rule", "")]
    L += ["", "## 7. Recommendation", "", f"**{r.get('recommendation', 'n/a')}** · confidence **{r.get('confidence', 'n/a')}**", "",
          _recommendation_sentence(d), "",
          f"_Rule (fixed, from the verdicts; not the model's choice): {r.get('rule', '').split(';')[0]}"
          + (f"; confidence lowered for {', '.join(lowered)}" if lowered else "") + "._", ""]
    L += ["---", f"_Run: {lg.get('wall_seconds')} s, {lg.get('llm_calls')} model calls, {lg.get('tokens_in')} in / {lg.get('tokens_out_incl_thinking')} out tokens, "
          f"est. ${lg.get('estimated_cost_usd')} ({lg.get('provider', 'gemini')}; {lg.get('cost_note', '')})._", ""]
    return "\n".join(L)
