"""Step 6: recompute reported values from the folder's data (and later: run the folder's code).

Everything runs on a TEMP COPY of the folder. Inputs are hashed before and after to prove they were not modified.
The model writes a script; code runs it with a timeout, parses its JSON and compares reported vs computed,
rounding-aware. The model never decides the match.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import config
from .forensic import interval, parse_num
from .ingest import sha256
from .llm import call_json
from .schemas import ScriptOut

PROMPT = """Write ONE Python 3 script that recomputes the target values below from the data files.

Working directory = the paper folder (use relative paths exactly as given). Available libraries: pandas, numpy, scipy,
openpyxl, xlrd, pyreadr. Excel sheets often have a title row above the header: use the header_row_index from the profile.
Do not modify or write any input file. Do not access the network.
For each target, compute the value in the SAME units and form as reported (e.g. a percentage if reported as %).
If a target cannot be computed from the files, output computed=null and say why in note.
At the end print exactly one line: RESULT_JSON=<json list>, each item:
{{"target_id": str, "computed": number or null, "file": str, "table": str (sheet/object), "columns": [str],
  "filter": str (rows used, in words), "n_used": int or null (the denominator / number of units actually used),
  "aligned": bool, "note": str}}
aligned = true ONLY if you applied exactly the population, subset, grouping, denominator and metric that the target
describes. aligned = false if you guessed columns, could not apply a stated grouping or exclusion, used a different
denominator, or the table may list only part of the units (e.g. only positive cases). Say what differs in note.
METRIC DEFINITIONS: when the paper does not state how a metric is computed (e.g. an index with several common
formulas), compute EVERY plausible definition and add "definitions": {{short name: value}} to the item ("computed" =
the one you think most likely). Never pick a definition because it gives the reported value.
COMPARISONS (if any, below): for each, compute the quantity for every listed group and add one item to the same
RESULT_JSON list: {{"comparison_id": str, "values": {{group label exactly as listed: number}}, "file": str,
"table": str, "columns": [str], "filter": str, "n_used": int or null (units used, all groups), "aligned": bool,
"note": str}}, plus "definitions": {{short name: {{group: number}}}} when the paper does not define the quantity.

If the AUTHORS' CODE was run (below), its saved outputs are under ./{author_dir}/<script>/...: when a target's value
is printed or saved there, read it from that file and give that path as "file".

AUTHORS' CODE RUNS:
{author}

TARGETS:
{targets}

COMPARISONS:
{comparisons}

FILE PROFILES:
{profiles}
{error}
"""


def _profiles(ing: dict, files: set[str], budget: int = 60_000) -> str:
    """Compact profile of every table in the target files. No per-file cut: a workbook with many sheets used to lose
    its later sheets (Table S8 was cut off). Tables named in the targets come first; the total is capped by budget."""
    out = []
    for e in ing["inventory"]:
        if e["path"] not in files:
            continue
        prof = e.get("profile") or {}
        head = {k: prof.get(k) for k in ("size_bytes", "sampled", "error", "unreadable", "json_type", "json_keys") if prof.get(k)}
        out.append(f"FILE {e['path']} {json.dumps(head, default=str)}")
        for tb in prof.get("tables", []):
            out.append("  " + json.dumps({
                "table": tb["name"], "n_rows": tb["n_rows"], "n_cols": tb["n_cols"],
                "header_row_index": tb.get("header_row_index"), "title_row": str(tb.get("title_row") or "")[:200],
                "columns": [str(c)[:60] for c in tb["columns"][:80]],
                "sample_rows": [[str(x)[:30] for x in row[:20]]
                                for row in (tb.get("sample_rows") or [])[:(30 if (tb.get("n_rows") or 0) <= 30 else 2)]],
            }, default=str))
    text = "\n".join(out)
    return text if len(text) <= budget else text[:budget] + "\n(profile truncated)"


def _hash_inputs(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): sha256(p) for p in folder.rglob("*") if p.is_file()}


AUTHOR_DIR = "_recheck_author_runs"


def run_script(code: str, folder: Path, author_outputs: Path | None = None) -> tuple[str, str, int | None]:
    with tempfile.TemporaryDirectory(prefix="recheck_") as tmp:
        work = Path(tmp) / "paper"
        shutil.copytree(folder, work)
        if author_outputs and author_outputs.exists():
            shutil.copytree(author_outputs, work / AUTHOR_DIR)
        script = Path(tmp) / "recompute.py"
        script.write_text(code, encoding="utf-8")
        try:
            r = subprocess.run([sys.executable, "-I", str(script)], cwd=work, capture_output=True, text=True,
                               timeout=config.RUN_PYTHON_TIMEOUT_S, encoding="utf-8", errors="replace")
            return r.stdout[-config.RUN_OUTPUT_CAP_CHARS:], r.stderr[-4000:], r.returncode
        except subprocess.TimeoutExpired:
            return "", f"timeout after {config.RUN_PYTHON_TIMEOUT_S}s", None


NUM = r"\d[\d,]*\.?\d*"
UNITS = r"(?:patients|tumou?rs|cancers|individuals|samples|controls|cases|participants|subjects|persons|people|cells|mice|donors|families)"
HEDGE_NOTE = re.compile(r"heuristic|assum|guess|approximat|unclear|not (?:sure|certain)|could not (?:find|identify|apply)|"
                        r"proxy|instead of|differs?|different (?:denominator|subset|definition)|only (?:positive|cases with)", re.I)


# Adjusted or model-based values (decided 8 Dec, after a false Contradicted on an adjusted odds ratio). If the
# paper's value is adjusted or comes from a model and the script computed a crude one, they are different metrics.
ADJUSTED_TEXT = re.compile(
    r"\badjust(?:ed|ing|ment)\b|\bcontroll?(?:ing|ed) for\b|\bmultivariab|\bmultivariate\b|\bregression\b|"
    r"\b(?:logistic|cox|poisson|mixed|linear|proportional[- ]hazards?) model|\bmodel-based\b|\bcovariates?\b|"
    r"\b(?:accounting|accounted) for\b|\b(?:irrespective|independent(?:ly)?) of\s+(?:\w+\s+){0,2}"
    r"(?:variables|covariates|factors|confounders|age|sex|income|education)\b", re.I)
UNADJUSTED_TEXT = re.compile(r"\bunadjusted\b|\bcrude\b|\bnon-?adjusted\b|\bnot adjusted\b", re.I)
EFFECT_MEASURE = re.compile(r"\bratio\b|\brisk\b|\bodds\b|\bhazard|\bfactor of\b|-?fold\b|\bassociat|\beffect\b|"
                            r"\bcoefficient|\bbeta\b|\u03b2|\belasticit|\bdifference\b|\brelative\b|\bincrease[sd]?\b|"
                            r"\bdecrease[sd]?\b|\bgap\b|\bpremium\b|\bslope\b", re.I)
SCRIPT_MODEL = re.compile(r"\b(?:fitted|fit (?:a|the)|logistic regression|cox (?:model|regression)|glm|ols|statsmodels|"
                          r"lifelines|adjusted for|adjusting for|controlling for|multivariab\w*|covariates? included)\b", re.I)


TABLE_READ = re.compile(r"\b(?:read|taken|copied|looked up)\s+(?:directly\s+)?(?:from|off)\b|\bas (?:printed|reported) in\b",
                        re.I)


def adjusted_vs_crude(run: dict, target: dict) -> str | None:
    """A reason if the paper's value is adjusted or model-based (its quote, the text around it, or the target says so)
    while the script computed a crude value (it says so, or it fitted no model). Effect measures only: a count or a
    proportion is not 'adjusted'."""
    paper = " ".join(x for x in (target.get("quote"), target.get("context"), target.get("description"),
                                 *(target.get("sibling_quotes") or [])) if x)
    if not EFFECT_MEASURE.search(" ".join(x for x in (target.get("quote"), target.get("description")) if x)):
        return None
    m = ADJUSTED_TEXT.search(paper)
    if not m:
        return None
    if UNADJUSTED_TEXT.search(target.get("quote") or ""):     # the paper itself reports the crude value here
        return None
    said = " ".join(str(run.get(k) or "") for k in ("note", "filter"))
    own = re.sub(r"paper'?s?[^.;]*", "", said, flags=re.I)    # what the script says about its own value
    if SCRIPT_MODEL.search(own) and not UNADJUSTED_TEXT.search(own):
        return None
    if TABLE_READ.search(own):        # the value was read from a table that already holds the paper's (adjusted) value
        return None
    return (f"the paper's value is adjusted or model-based ('{m.group(0)}' in the paper's text) but the script "
            f"computed a crude value: different metrics")


def _ints(s: str) -> set[int]:
    return {int(x.replace(",", "")) for x in re.findall(r"\d[\d,]*", s or "") if x.replace(",", "").isdigit()}


# Units of analysis across fields (clinical, omics, ecology, social science, lab work). Plural forms handled below.
UNIT_WORDS = {
    "sample", "patient", "subject", "participant", "individual", "donor", "case", "tumor", "tumour",
    "specimen", "person", "people", "animal", "mouse", "mice", "rat", "fish", "plant", "tree", "cell", "nucleus",
    "nuclei", "biopsy", "embryo", "larva", "larvae", "organoid", "isolate", "strain", "culture", "clone", "colony",
    "proband", "family", "pedigree", "twin", "volunteer", "respondent", "student", "pupil", "child", "infant",
    "household", "user", "worker", "employee", "firm", "school", "hospital", "site", "plot", "eye", "tooth",
    "record", "encounter", "admission", "visit", "image", "slide", "well", "library",
}
ID_TOKENS = {"id", "ids", "#", "no", "nr", "num", "number", "code", "name", "barcode", "barcodes", "identifier",
             "label", "key", "accession", "uid", "uuid", "index", "idx"}
# Identifier columns that need no unit word (common abbreviations across fields).
ID_ALONE = {"id", "ids", "usubjid", "barcode", "barcodes", "identifier", "uid", "uuid", "accession", "pid", "sid", "ptid",
            "subjid", "subjectid", "iid", "fid", "eid", "mrn", "rid", "cellid", "sampleid", "patientid", "caseid",
            "donorid", "specimenid", "participantid", "seqn", "respid", "hhid", "studyid"}


def _singular(w: str) -> str:
    if w in UNIT_WORDS:
        return w
    for suf, rep in (("ies", "y"), ("es", ""), ("s", "")):
        if w.endswith(suf) and w[: len(w) - len(suf)] + rep in UNIT_WORDS:
            return w[: len(w) - len(suf)] + rep
    return w


def _tokens(name: str) -> list[str]:
    """'SubjectID' -> subject, id; 'cell_barcode' -> cell, barcode; 'Sample ID #' -> sample, id, #; 'pt_id2' -> pt, id."""
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", name or "")
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", s)
    out = []
    for tok in re.findall(r"[a-z]+|#", s.lower()):
        tok = _singular(tok)
        # glued forms without separators: 'subjectid', 'cellbarcode'
        glued = next((u for u in UNIT_WORDS if tok.startswith(u) and tok[len(u):] in ID_TOKENS), None)
        out += [glued, tok[len(glued):]] if glued and tok not in ID_ALONE else [tok]
    return out


def is_unit_id_column(name: str) -> bool:
    """A column that identifies units of analysis, judged by its name only: one unit word plus identifier tokens
    ('Sample', 'Patient_ID', 'Sample ID #', 'SubjectID', 'cell_barcode'), or a known identifier name ('id', 'barcode',
    'eid', 'SEQN'). 'Tumor type', 'tumor_count', 'case_status', 'patient age' are not."""
    toks = _tokens(name)
    if not toks:
        return False
    if len(toks) == 1 and toks[0] in ID_ALONE:
        return True
    units = [x for x in toks if x in UNIT_WORDS]
    rest = [x for x in toks if x not in UNIT_WORDS]
    if len(units) == 1 and not rest:
        # a bare unit word names IDs only in the singular ('Sample'); 'Samples', 'Trees', 'Cells' hold counts
        raw = re.findall(r"[a-z]+", (name or "").lower())
        return len(raw) == 1 and raw[0] in UNIT_WORDS
    return len(units) == 1 and all(x in ID_TOKENS for x in rest)


COUNT_COL = re.compile(r"count|total|number|^n$|^n_|_n$|\bn\b|pct|percent|%|freq|rate|proportion|fraction|ratio|"
                       r"mean|median|average|sum\b", re.I)


def _cols(columns) -> list[str]:
    if isinstance(columns, (list, tuple)):
        return [str(c) for c in columns]
    s = str(columns or "")
    return [c.strip(" '\"[]") for c in re.split(r"[,;]", s) if c.strip(" '\"[]")]


def load_table(path: Path, table: str | None):
    """The table a script used, read by code (header row detected as in profiling). None if not loadable."""
    import pandas as pd
    from .ingest import _header_row
    ext = path.suffix.lower()
    if not path.exists() or path.stat().st_size > config.MAX_FILE_BYTES_FULL:
        return None
    try:
        if ext in (".rda", ".rdata", ".rds"):
            import pyreadr
            res = pyreadr.read_r(str(path))
            if table in res:
                return res[table]
            return next(iter(res.values())) if len(res) == 1 else None
        if ext in (".csv", ".tsv", ".txt", ".tab"):
            raw = pd.read_csv(path, sep="\t" if ext in (".tsv", ".tab") else None, engine="python", header=None,
                              on_bad_lines="skip")
        elif ext in (".xlsx", ".xlsm", ".xls"):
            xl = pd.ExcelFile(path)
            sheet = table if table in xl.sheet_names else (xl.sheet_names[0] if len(xl.sheet_names) == 1 else None)
            if sheet is None:
                return None
            raw = xl.parse(sheet, header=None)
        elif ext == ".parquet":
            return pd.read_parquet(path)
        elif ext in (".sas7bdat", ".xpt", ".dta"):
            from .ingest import read_stats_file
            return read_stats_file(path)
        else:
            return None
        h = _header_row(raw)
        df = raw.iloc[h + 1:].copy()
        df.columns = [str(c) for c in raw.iloc[h].tolist()]
        return df
    except Exception:  # noqa: BLE001
        return None


def _count_of_units(df, c) -> bool:
    """A numeric column named with a PLURAL unit word ('participants_at_risk', 'incident_cases', 'Patients') holds
    counts of units per row: the table is a summary, not one row per unit."""
    import pandas as pd
    words = re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", str(c)).lower())
    plural = any(w != _singular(w) and _singular(w) in UNIT_WORDS for w in words)
    if not plural or is_unit_id_column(str(c)):
        return False
    vals = pd.to_numeric(df[c].dropna().astype(str).str.replace(",", ""), errors="coerce")
    return len(vals) > 0 and vals.notna().mean() > 0.8


# Columns that structure a study into units numbered separately ('subject 1' at every site, 'N1A1' in every season).
# Repeated-measure columns (visit, time, gene, type) are deliberately not here: they would count a unit several times.
NEST_WORDS = {"study", "studyname", "site", "centre", "center", "cohort", "batch", "species", "colony", "island",
              "region", "country", "school", "clinic", "hospital", "plate", "lab", "laboratory", "population", "farm",
              "block", "season", "trial", "district", "village"}


def _nesting_columns(df, id_col) -> list[str]:
    out = []
    for c in df.columns:
        k = df[c].nunique(dropna=True)
        if c == id_col or (is_unit_id_column(str(c)) and k > 10):
            continue                          # another ID column, not a grouping ('site' with 3 values is a group)
        if any(tok in NEST_WORDS for tok in _tokens(str(c))) and 2 <= k <= 50:
            out.append(c)
    return out


def units_in_file(folder: Path, file: str | None, table: str | None, columns) -> dict | None:
    """Distinct units of analysis actually present in the table the script used, counted BY CODE.
    1. a unit-ID column the script used; 2. else any unit-ID column in the table; 3. else distinct rows, recorded as
    approximate. A summary table (count/percentage columns, one row per group) cannot be checked this way:
    returned with summary_table=True so the guard records the check as not applicable instead of blocking.
    None when the table cannot be read."""
    if not file:
        return None
    df = load_table(Path(folder) / file, table)
    if df is None:
        return None
    used = [c for c in _cols(columns) if c in df.columns]
    for pool in (used, [str(c) for c in df.columns]):
        best = None
        for c in pool:
            if not is_unit_id_column(c):
                continue
            col = df[c].dropna()
            if col.empty:
                continue
            n = int(col.astype(str).nunique())
            if len(_tokens(c)) == 1 and _tokens(c)[0] in UNIT_WORDS and n <= 10:
                continue                      # a bare 'Case' / 'Tumor' column with few values is a group, not IDs
            nest = _nesting_columns(df, c) if n < len(col) else []
            if nest:                          # IDs numbered within a study/site/species: count the combinations
                n = int(df.dropna(subset=[c])[[c] + nest].astype(str).drop_duplicates().shape[0])
            if best is None or n > best["n"]:
                best = {"n": n, "column": c, "file": file, "table": table, "approximate": False, "nested_in": nest}
        if best:
            return best
    summary = any(COUNT_COL.search(str(c)) or _count_of_units(df, c) for c in df.columns)
    return {"n": int(len(df.dropna(how="all").drop_duplicates())), "column": None, "file": file, "table": table,
            "approximate": True, "summary_table": summary}


_FRACTION = re.compile(rf"({NUM})\s*(?:of|/|out of)\s*({NUM})(?:\s+[^\s()]+){{0,3}}?\s*\(\s*({NUM})\s*%", re.I)


def _num(x: str) -> float:
    return float(x.replace(",", ""))


def stated_fraction_denominators(text: str, reported: str | None = None) -> set[int]:
    """Denominators the paper states as 'k of N <words> (p%)' or 'k/N (p%)', kept only when k/N really is p% (so the
    sentence itself proves N is the base of that percentage, whatever the noun). With a reported percentage, only
    fractions giving that percentage count."""
    want = None
    m = re.search(rf"({NUM})\s*%", reported or "")
    if m:
        want = _num(m.group(1))
    out = set()
    for k, n, pct in _FRACTION.findall(text or ""):
        try:
            k, n, pct = _num(k), _num(n), _num(pct)
        except ValueError:
            continue
        if n <= 0 or k > n or abs(100 * k / n - pct) > 0.6:
            continue
        if want is not None and abs(pct - want) > 0.05:
            continue
        out.add(int(n))
    return out


def sibling_quotes(target: dict, targets: list[dict]) -> list[str]:
    """Quotes of the claim's other targets that report the same value: the paper may give the value's denominator in
    one sentence ('18 of 149 tumors (12%)') and only the percentage in another ('in 12% of patients')."""
    same = re.sub(r"\s+", "", target.get("reported_value") or "")
    return [t.get("quote") or "" for t in targets
            if t is not target and t.get("claim_id") == target.get("claim_id") and same
            and re.search(rf"({NUM})\s*%", same) and re.sub(r"\s+", "", t.get("reported_value") or "") == same]


def alignment_guard(run: dict, target: dict, units: dict | None = None) -> list[str]:
    """Fixed checks before a recomputation may count as evidence. A mismatch from a run that fails any of them is
    never a contradiction: it becomes a question for the authors. Returns the reasons (empty = aligned)."""
    reasons = []
    if not run.get("aligned"):
        reasons.append("the recompute script reported it could not match the paper's exact population or metric")
    if HEDGE_NOTE.search(run.get("note") or ""):
        reasons.append(f"the script's note signals a guess or a difference: {str(run.get('note'))[:120]!r}")
    stated = set()
    for txt in (target.get("description", ""), target.get("quote", "")):
        for m in re.finditer(rf"(?:out of|of|among|in)\s+(?:the\s+)?({NUM})\s+(?:\w+\s+){{0,2}}{UNITS}|\(({NUM})\s+{UNITS}\)|({NUM})\s+{UNITS}\s+(?:evaluated|studied|tested|analy[sz]ed)", txt, re.I):
            stated |= _ints(next(g for g in m.groups() if g))
        stated |= stated_fraction_denominators(txt, target.get("reported_value"))
    for txt in target.get("sibling_quotes") or []:      # the same reported value quoted elsewhere for this claim
        stated |= stated_fraction_denominators(txt, target.get("reported_value"))
    adj = adjusted_vs_crude(run, target)
    if adj:
        reasons.append(adj)
    n_used = run.get("n_used")
    if stated and isinstance(n_used, (int, float)) and int(n_used) not in stated:
        reasons.append(f"denominator differs: the paper states {sorted(stated)}, the script used {int(n_used)}")
    if units and not units.get("summary_table"):
        # counted by code, not reported by the script: a population smaller than the paper's is never comparable
        what = (f"{units['n']} distinct rows (approximate: no unit-ID column found)" if units.get("approximate")
                else f"{units['n']} distinct '{units['column']}' values"
                     + (f" within {', '.join(map(str, units['nested_in']))}" if units.get("nested_in") else ""))
        if isinstance(n_used, (int, float)) and units["n"] < int(n_used):
            reasons.append(f"the file holds only {what} but the script used n = {int(n_used)}: "
                           f"the denominator was not counted from the data")
        if stated and units["n"] < max(stated):
            reasons.append(f"population smaller than the paper's: {units['file']} has {what}, "
                           f"the paper states {max(stated)}")
    try:
        c = float(run.get("computed"))
        rep_iv = interval(re.search(NUM, target.get("reported_value") or "").group(0).replace(",", ""))
        if "%" in (target.get("reported_value") or "") and c in (0.0, 100.0) and rep_iv and 0 < rep_iv[0] and rep_iv[1] < 100:
            reasons.append(f"degenerate result {c:g}%: the table may list only part of the units")
    except (TypeError, ValueError, AttributeError):
        pass
    return reasons


def _several_numbers(reported: str) -> bool:
    """'40 to 75%' or '12% ...; 18% ...' hold several values: one computed number cannot test them all.
    'k of n' is one value (k) with its denominator."""
    s = reported or ""
    if re.fullmatch(rf"\s*{NUM}\s*%?\s*(?:of|/)\s*{NUM}\s*", s):
        return False
    return len(re.findall(NUM, s)) > 1


def compare(reported: str, computed) -> dict:
    """Rounding-aware: match if computed rounds to the reported value at its printed precision."""
    from .numguard import numbers as _nums, satisfies, threshold_op
    rv = _nums(reported or "", skip_labels=False)
    op = threshold_op(reported or "", rv[0]) if len(rv) == 1 else None
    if op:                                   # '>95%', 'P < 0.01': directional, not rounding
        try:
            c = float(computed)
        except (TypeError, ValueError):
            return {"match": None, "detail": f"computed value '{computed}' is not a number"}
        x = rv[0]
        if "%" in reported and abs(c) <= 1 and satisfies(op, c * 100, x) != satisfies(op, c, x):
            return {"match": None, "detail": f"computed {c:.6g} vs reported {reported}: fraction and percent readings disagree"}
        ok = satisfies(op, c * 100, x) if ("%" in reported and abs(c) <= 1) else satisfies(op, c, x)
        return {"match": ok, "detail": f"computed {c:.6g} {'satisfies' if ok else 'does not satisfy'} reported {reported}"}
    if _several_numbers(reported):
        return {"match": None, "detail": f"reported value '{reported}' holds several numbers; one computed value cannot test it"}
    m = re.search(r"-?\d[\d,]*\.?\d*(?:\s*[x×]\s*10\s*[-−]\s*\d+)?", reported or "")
    if computed is None or not m:
        return {"match": None, "detail": "nothing to compare"}
    rep = m.group(0).replace(",", "")
    iv = interval(rep)
    try:
        c = float(computed)
    except (TypeError, ValueError):
        return {"match": None, "detail": f"computed value '{computed}' is not a number"}
    if iv and iv[0] <= c <= iv[1]:
        return {"match": True, "detail": f"computed {c:.6g} rounds to reported {reported}"}
    # percent vs fraction reading: a fraction for a printed percentage, or a percentage for a printed fraction
    # (never the reverse: '0%' is not matched by 5.3 read as 0.053)
    pct_printed = "%" in reported
    if iv and (iv[0] <= c * 100 <= iv[1] or (not pct_printed and iv[0] <= c / 100 <= iv[1])):
        return {"match": True, "detail": f"computed {c:.6g} matches reported {reported} as a percentage/fraction"}
    return {"match": False, "detail": f"computed {c:.6g} vs reported {reported}"}


async def reproduce(S: dict, ledger) -> None:
    ing = S["ing"]
    folder = Path(ing["folder"])
    # Code downloaded from the internet is listed and profiled but not executed unless AUDITOR_RUN_FETCHED_CODE=1.
    code_files = [e["path"] for e in ing["inventory"] if e["kind"] == "code"
                  and (not e.get("fetched") or config.RUN_FETCHED_CODE)]
    S["code_files"] = code_files
    S["fetched_code_not_run"] = sum(1 for e in ing["inventory"] if e["kind"] == "code" and e.get("fetched")
                                    and not config.RUN_FETCHED_CODE)
    S["runs"] = []
    targets = S.get("targets") or []
    before = _hash_inputs(folder)
    author_dir = None
    if code_files:
        import asyncio
        from .authorcode import run_author_code
        author_dir = Path(tempfile.mkdtemp(prefix="recheck_author_"))
        S["author_code_runs"] = await asyncio.to_thread(run_author_code, folder, code_files, author_dir)
    comps = S.get("comparisons") or []
    S["comparison_runs"] = []
    if not targets and not comps:
        S["repro_note"] = "no value in the paper could be recomputed from the folder's files"
        S["inputs_unchanged"] = before == _hash_inputs(folder)
        return
    files = {f for t in targets for f in t["files"]} | {f for c in comps for f in c["files"]}
    tblock = "\n".join(json.dumps({k: t[k] for k in ("target_id", "description", "reported_value", "files")})
                       for t in targets) or "(none)"
    cblock = "\n".join(json.dumps({k: c[k] for k in ("comparison_id", "variable", "groups", "metric_defined_in_paper", "files")})
                       for c in comps) or "(none)"
    error, results, log = "", None, []
    for attempt in range(2):
        out: ScriptOut = await call_json(PROMPT.format(targets=tblock, comparisons=cblock, profiles=_profiles(ing, files),
                                                       error=error,
                                                       author=_author_block(S.get("author_code_runs")), author_dir=AUTHOR_DIR),
                                         ScriptOut, step="6_reproduce", ledger=ledger, tier="main")
        stdout, stderr, rc = run_script(out.code, folder, author_dir)
        log.append({"attempt": attempt + 1, "code": out.code, "stdout": stdout[-3000:], "stderr": stderr[-2000:], "returncode": rc})
        m = re.search(r"RESULT_JSON=(\[.*\])", stdout, re.S)
        if m:
            try:
                results = json.loads(m.group(1))
                break
            except json.JSONDecodeError:
                pass
        error = f"\nYOUR PREVIOUS SCRIPT FAILED. stderr:\n{stderr[-1500:]}\nstdout tail:\n{stdout[-800:]}\nFix it."
    S["inputs_unchanged"] = before == _hash_inputs(folder)
    S["repro_log"] = log
    if results is None:
        S["failures"].append({"step": "6_reproduce", "error": "recompute script did not produce results after 2 attempts"})
        return
    tmap = {t["target_id"]: t for t in targets}
    valid_files = {e["path"] for e in ing["inventory"]}
    unreadable = unreadable_files(ing)
    comp_results = [r for r in results if isinstance(r, dict) and r.get("comparison_id") is not None]
    results = [r for r in results if isinstance(r, dict) and r.get("comparison_id") is None]
    fits = fit_definitions(results, tmap)
    author_files = {f"{AUTHOR_DIR}/{p.relative_to(author_dir).as_posix()}" for p in author_dir.rglob("*") if p.is_file()} if author_dir else set()
    for r in results:
        t = tmap.get(str(r.get("target_id")))
        if not t:
            continue
        cmp_ = compare(t["reported_value"], r.get("computed"))
        units = units_in_file(folder, r.get("file"), r.get("table"), r.get("columns")) if r.get("file") in valid_files else None
        guard = alignment_guard(r, {**t, "sibling_quotes": sibling_quotes(t, targets),
                                    "context": text_around(ing, t.get("doc"), t.get("page"), t.get("quote"))}, units)
        if r.get("file") in unreadable:
            guard = [f"file could not be read in full (it may be truncated or damaged); cause not determined "
                     f"({unreadable[r['file']]}): a value computed from it is not comparable"] + guard
        dfit = definition_issue(fits.get(str(r.get("target_id"))))
        if dfit:
            guard = guard + [dfit]
        from_author = r.get("file") in author_files
        pointer_ok = r.get("file") in valid_files or from_author
        S["runs"].append({
            "target_id": t["target_id"], "claim_id": t["claim_id"], "description": t["description"],
            "reported": t["reported_value"], "reported_quote": t["quote"], "doc": t["doc"], "page": t["page"],
            "computed": r.get("computed"), "file": r.get("file"), "table": r.get("table"), "columns": r.get("columns"),
            "filter": r.get("filter"), "n_used": r.get("n_used"), "aligned": not guard,
            "script_said_aligned": bool(r.get("aligned")), "alignment_issues": guard,
            "note": r.get("note", ""), "pointer_verified": pointer_ok, "units_in_file": units, **cmp_,
            "tier": 1 if from_author or _is_raw(r, ing) else 2,
            "from_author_code": from_author,
            "definition_fit": fits.get(str(r.get("target_id"))),
        })
    S["comparison_runs"] = comparison_runs(comps, comp_results, folder, ing, valid_files, unreadable)
    await _confirm_mismatches(S, ing, folder, author_dir, tmap, ledger)
    await _confirm_reversals(S, ing, folder, author_dir, ledger)
    S["inputs_unchanged"] = before == _hash_inputs(folder)


def text_around(ing: dict, doc, page, quote, width: int = 400) -> str:
    """The paper's own text around a quote (same page, +-width characters), for checks on how the value is defined."""
    from .quotes import norm
    for d in ing.get("docs", []):
        if doc and d.get("doc") != doc:
            continue
        for pg in d.get("pages", []):
            if page and pg.get("page") != page:
                continue
            # rejoin words hyphenated at a line end ("Adjust-\nment"), then single spaces
            text = " ".join(re.sub(r"-[ \t]*\n[ \t]*", "", pg.get("text") or "").split())
            nq = norm(quote or "")[:60]
            if not nq:
                continue
            # normalized characters mapped back to their position in `text` (PDF quotes differ in spacing/hyphens)
            chars, pos = [], []
            for i, ch in enumerate(text):
                for c in norm(ch):
                    chars.append(c)
                    pos.append(i)
            j = "".join(chars).find(nq)
            if j < 0:
                j = "".join(chars).replace("-", "").find(nq.replace("-", ""))
                if j >= 0:      # rare: a hyphen-space break inside the quote; locate approximately
                    j = min(j, len(pos) - 1)
            if j >= 0:
                i = pos[j]
                return text[max(0, i - width):i + len(quote or "") + width]
    return ""


def unreadable_files(ing: dict) -> dict:
    """Data files the profiler failed to read (corrupt, truncated, wrong format): path -> error."""
    return {e["path"]: (e.get("profile") or {}).get("error") for e in ing.get("inventory", [])
            if (e.get("profile") or {}).get("error")}


CONFIRM_PROMPT = """A first script recomputed values from a paper's data and did NOT get the value the paper reports.
Before anyone says the paper is wrong, check independently. Write ONE new Python 3 script, from scratch, that:
1. inspects the relevant table first (print nothing else; work it out in code): which rows are units of analysis,
   duplicates, controls vs cases, header/title rows, and the grouping, exclusions and denominator the description states;
2. recomputes each target under the paper's stated definition;
3. also tries the other readings the description or table allow (e.g. excluding controls, de-duplicating, a different
   denominator, a stated grouping) and reports whether ANY of them gives the reported value;
4. prefers a DIFFERENT file or table than the first script when another one holds the same quantity, or else a
   genuinely different method (different columns or unit of counting); a re-run of the first script's method on the
   same file is not a check. Count the denominator from the data; never copy it from the paper.
Working directory = the paper folder (relative paths as given). Libraries: pandas, numpy, scipy, openpyxl, xlrd, pyreadr.
Do not modify any input file. No network.
At the end print exactly one line: RESULT_JSON=<json list>, each item:
{{"target_id": str, "computed": number or null (under the paper's stated definition), "n_used": int or null,
  "file": str (relative path the computed value comes from), "table": str or null, "columns": [str],
  "method": str (one line: how it differs from the first script),
  "reported_value_reproducible": bool (true if any defensible reading gives the reported value), "reading_that_matches": str,
  "note": str}}

FIRST SCRIPT RESULTS (do not trust them):
{first}

TARGETS:
{targets}

FILE PROFILES:
{profiles}
{error}
"""


async def _confirm_mismatches(S, ing, folder, author_dir, tmap, ledger) -> None:
    """Strict Contradicted rule: an aligned mismatch counts only if a second, independent script confirms it.
    Otherwise the run is marked not aligned (a limit of our check, never a finding about the paper)."""
    suspects = [r for r in S["runs"] if r["match"] is False and r["aligned"] and r["pointer_verified"]]
    if not suspects:
        return
    first = "\n".join(json.dumps({k: r[k] for k in ("target_id", "computed", "n_used", "filter", "note")}, default=str)
                      for r in suspects)
    targets = [tmap[r["target_id"]] for r in suspects]
    tblock = "\n".join(json.dumps({k: t[k] for k in ("target_id", "description", "reported_value", "files")}) for t in targets)
    files = {f for t in targets for f in t["files"]}
    error, results = "", None
    for attempt in range(2):
        out: ScriptOut = await call_json(CONFIRM_PROMPT.format(first=first, targets=tblock, profiles=_profiles(ing, files),
                                                               error=error),
                                         ScriptOut, step="6_confirm", ledger=ledger, tier="main")
        stdout, stderr, rc = run_script(out.code, folder, author_dir)
        S.setdefault("repro_log", []).append({"attempt": f"confirm-{attempt + 1}", "code": out.code, "stdout": stdout[-3000:],
                                              "stderr": stderr[-2000:], "returncode": rc})
        m = re.search(r"RESULT_JSON=(\[.*\])", stdout, re.S)
        if m:
            try:
                results = {str(x.get("target_id")): x for x in json.loads(m.group(1))}
                break
            except json.JSONDecodeError:
                pass
        error = f"\nYOUR PREVIOUS SCRIPT FAILED. stderr:\n{stderr[-1500:]}\nstdout tail:\n{stdout[-800:]}\nFix it."
    valid_files = {e["path"] for e in ing["inventory"]} - set(unreadable_files(ing))
    for r in suspects:
        c = (results or {}).get(r["target_id"])
        if c is not None:
            r["confirmation"] = {k: c.get(k) for k in ("computed", "n_used", "file", "table", "columns", "method",
                                                         "reported_value_reproducible", "reading_that_matches")}
            r["confirmation"]["note"] = str(c.get("note"))[:200]
        indep = independence(r, c, folder, tmap[r["target_id"]], valid_files) if c is not None else None
        other_file = c is not None and c.get("file") in valid_files and c.get("file") != r.get("file")
        if c is None:
            why = "a second, independent recomputation could not be completed, so the mismatch is unconfirmed"
        elif other_file and indep is None and not _agree(r.get("computed"), c.get("computed")):
            # same quantity, two files in the folder, two answers: a finding about the data, not about our check
            r["files_inconsistent"] = {
                "file_a": r.get("file"), "value_a": r.get("computed"), "file_b": c.get("file"), "value_b": c.get("computed"),
                "text": (f"{r['description'][:120]}: {r.get('file')} gives {_fmt(r.get('computed'))}, "
                         f"{c.get('file')} gives {_fmt(c.get('computed'))} (paper reports {r['reported']})")}
            why = "two data files in the folder give different values for this number (reported as a finding)"
        elif indep:
            why = f"the second recomputation is not independent: {indep}"
        elif c.get("reported_value_reproducible"):
            why = f"a second recomputation reproduced the reported value under another reading: {str(c.get('reading_that_matches'))[:160]}"
        elif compare(r["reported"], c.get("computed"))["match"] is not False:
            why = f"a second recomputation did not confirm the mismatch (it computed {c.get('computed')})"
        else:
            two = compare(str(r["computed"]), c.get("computed"))["match"]
            if two is True or (isinstance(c.get("computed"), (int, float)) and isinstance(r["computed"], (int, float))
                               and abs(float(c["computed"]) - float(r["computed"])) <= 0.01 * max(1.0, abs(float(r["computed"])))):
                r["confirmed_by"] = {"computed": c.get("computed"), "n_used": c.get("n_used"), "note": str(c.get("note"))[:200]}
                continue                                    # two independent scripts agree: the mismatch stands
            why = f"two recomputations disagree with each other ({r['computed']} vs {c.get('computed')})"
        r["aligned"] = False
        r["alignment_issues"] = (r.get("alignment_issues") or []) + [why]


def _agree(a, b) -> bool:
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return False
    return abs(a - b) <= 0.01 * max(1.0, abs(a))


def _fmt(x) -> str:
    try:
        return f"{float(x):.4g}"
    except (TypeError, ValueError):
        return str(x)


def independence(r: dict, c: dict, folder: Path, target: dict, valid_files: set) -> str | None:
    """None if the confirmation is independent of the first run, else why not. Independent = it names the file it
    computed from, that file is in the folder, it passes the same population checks, and it used a different file,
    table or set of columns than the first script."""
    f = c.get("file")
    if not f or f not in valid_files:
        return "it did not name a file from the folder for its value"
    units = units_in_file(folder, f, c.get("table"), c.get("columns"))
    issues = [x for x in alignment_guard({"aligned": True, "n_used": c.get("n_used"), "note": ""}, target, units)
              if not x.startswith("the recompute script")]
    if issues:
        return issues[0]
    same_file = f == r.get("file") and str(c.get("table") or "") == str(r.get("table") or "")
    if same_file and {x.lower() for x in _cols(c.get("columns"))} == {x.lower() for x in _cols(r.get("columns"))}:
        return f"it used the same file, table and columns as the first script ({f})"
    return None


def _is_raw(r: dict, ing: dict) -> bool:
    """Tier 1 if the table looks participant-level (many rows), tier 2 if it is a summary table."""
    for e in ing["inventory"]:
        if e["path"] == r.get("file"):
            for t in (e.get("profile") or {}).get("tables", []):
                if str(t["name"]) == str(r.get("table")) or len((e.get("profile") or {}).get("tables", [])) == 1:
                    return t.get("n_rows", 0) >= 100
    return False


def _author_block(runs) -> str:
    if not runs:
        return "(no code in the folder)"
    out = []
    for r in runs:
        out.append(f"- {r['file']}: {r.get('status')}; outputs saved in {AUTHOR_DIR}/{r.get('saved_to', '')}/: "
                   f"{', '.join(r['outputs'][:20]) or 'none'} (+ _stdout.txt)\n  stdout tail: {r['stdout_tail'][-1500:]!r}")
    return "\n".join(out)


# ---------------------------------------------------------------- metric definitions and comparisons

def fit_definitions(results: list[dict], tmap: dict) -> dict:
    """When the paper does not define a metric, the script computes every plausible definition. A definition fits if
    it reproduces EVERY reported value of the targets that share those definitions (same claim, same set of names).
    One fit: its values are used. Several fits: used, but confidence is Low with a note. None: not comparable.
    Returns target_id -> {"status": "one" | "several" | "none", "definitions": [...], "fitting": [...]}."""
    groups: dict[tuple, list[dict]] = {}
    for r in results:
        t = tmap.get(str(r.get("target_id")))
        defs = r.get("definitions") if isinstance(r.get("definitions"), dict) else {}
        defs = {str(k): v for k, v in defs.items() if parse_num(v) is not None}
        if not t or len(defs) < 2:
            continue
        r["definitions"] = defs
        groups.setdefault((t["claim_id"], tuple(sorted(defs))), []).append(r)
    out = {}
    for (_, names), items in groups.items():
        fitting = [n for n in names
                   if all(compare(tmap[str(r["target_id"])]["reported_value"], r["definitions"][n])["match"] is True
                          for r in items)]
        status = "one" if len(fitting) == 1 else "several" if fitting else "none"
        for r in items:
            if fitting:
                r["computed"] = parse_num(r["definitions"][fitting[0]])
            out[str(r["target_id"])] = {"status": status, "definitions": list(names), "fitting": fitting,
                                        "targets": [str(x["target_id"]) for x in items]}
    return out


def definition_issue(fit: dict | None) -> str | None:
    if not fit or fit["status"] != "none":
        return None
    return (f"the paper does not define the metric and no single definition reproduces all its values "
            f"({', '.join(fit['targets'])}; tried: {', '.join(fit['definitions'])})")


def _comparison_target(comp: dict) -> dict:
    return {"description": comp["variable"], "quote": comp["quote"], "reported_value": ""}


def comparison_runs(comps: list[dict], comp_results: list[dict], folder: Path, ing: dict, valid_files: set,
                    unreadable: dict) -> list[dict]:
    from .direction import evaluate
    by_id = {str(r.get("comparison_id")): r for r in comp_results}
    runs = []
    for c in comps:
        r = by_id.get(str(c["comparison_id"]))
        if r is None:
            guard = ["the script gave no values for this comparison"]
            units = None
        else:
            units = units_in_file(folder, r.get("file"), r.get("table"), r.get("columns")) if r.get("file") in valid_files else None
            guard = alignment_guard(r, _comparison_target(c), units)
            if r.get("file") in unreadable:
                guard = [f"file could not be read in full (it may be truncated or damaged); cause not determined "
                         f"({unreadable[r['file']]}): values computed from it are not comparable"] + guard
        r = r or {}
        runs.append({
            "comparison_id": c["comparison_id"], "claim_id": c["claim_id"], "quote": c["quote"], "doc": c["doc"],
            "page": c["page"], "variable": c["variable"], "groups": c["groups"],
            "file": r.get("file"), "table": r.get("table"), "columns": r.get("columns"), "filter": r.get("filter"),
            "n_used": r.get("n_used"), "note": str(r.get("note") or "")[:300], "units_in_file": units,
            "aligned": not guard, "alignment_issues": guard, "pointer_verified": r.get("file") in valid_files,
            "tier": 1 if r and _is_raw(r, ing) else 2, **evaluate(c, r or None),
        })
    return runs


CONFIRM_REVERSAL_PROMPT = """A first script computed group values from a paper's data and found the OPPOSITE order to
the one the paper states. Before anyone says the paper is wrong, check independently. Write ONE new Python 3 script,
from scratch, that:
1. inspects the relevant table first (work it out in code): which rows are units of analysis, duplicates, missing
   values, the groups and any exclusions the paper describes;
2. recomputes the quantity for every group under the paper's stated definition (every plausible definition if the
   paper states none, in "definitions");
3. prefers a DIFFERENT file or table than the first script when another one holds the same quantity, or else a
   genuinely different method (different columns or unit of counting). Count the units from the data.
Working directory = the paper folder (relative paths as given). Libraries: pandas, numpy, scipy, openpyxl, xlrd, pyreadr.
Do not modify any input file. No network.
At the end print exactly one line: RESULT_JSON=<json list>, each item:
{{"comparison_id": str, "values": {{group label exactly as listed: number}}, "definitions": {{name: {{group: number}}}}
  or {{}}, "n_used": int or null, "file": str, "table": str or null, "columns": [str],
  "method": str (one line: how it differs from the first script), "note": str}}

FIRST SCRIPT RESULTS (do not trust them):
{first}

COMPARISONS:
{comparisons}

FILE PROFILES:
{profiles}
{error}
"""


async def _confirm_reversals(S, ing, folder, author_dir, ledger) -> None:
    """A reversed order counts only if a second, independent script confirms it (same rule as a mismatching number)."""
    from .direction import REVERSED, evaluate
    suspects = [r for r in S.get("comparison_runs", []) if r.get("status") == REVERSED and r["aligned"] and r["pointer_verified"]]
    if not suspects:
        return
    comps = {c["comparison_id"]: c for c in S.get("comparisons") or []}
    first = "\n".join(json.dumps({k: r.get(k) for k in ("comparison_id", "values", "n_used", "file", "filter", "note")},
                                 default=str) for r in suspects)
    cblock = "\n".join(json.dumps({k: comps[r["comparison_id"]][k] for k in ("comparison_id", "variable", "groups", "files")})
                       for r in suspects)
    files = {f for r in suspects for f in comps[r["comparison_id"]]["files"]}
    error, results = "", None
    for attempt in range(2):
        out: ScriptOut = await call_json(CONFIRM_REVERSAL_PROMPT.format(first=first, comparisons=cblock,
                                                                        profiles=_profiles(ing, files), error=error),
                                         ScriptOut, step="6_confirm_order", ledger=ledger, tier="main")
        stdout, stderr, rc = run_script(out.code, folder, author_dir)
        S.setdefault("repro_log", []).append({"attempt": f"confirm-order-{attempt + 1}", "code": out.code,
                                              "stdout": stdout[-3000:], "stderr": stderr[-2000:], "returncode": rc})
        m = re.search(r"RESULT_JSON=(\[.*\])", stdout, re.S)
        if m:
            try:
                results = {str(x.get("comparison_id")): x for x in json.loads(m.group(1))}
                break
            except json.JSONDecodeError:
                pass
        error = f"\nYOUR PREVIOUS SCRIPT FAILED. stderr:\n{stderr[-1500:]}\nstdout tail:\n{stdout[-800:]}\nFix it."
    valid_files = {e["path"] for e in ing["inventory"]} - set(unreadable_files(ing))
    for r in suspects:
        comp = comps[r["comparison_id"]]
        c = (results or {}).get(str(r["comparison_id"]))
        if c is not None:
            r["confirmation"] = {k: c.get(k) for k in ("values", "n_used", "file", "table", "columns", "method")}
        indep = independence(r, c, folder, _comparison_target(comp), valid_files) if c is not None else None
        second = evaluate(comp, c) if c is not None else None
        if c is None:
            why = "a second, independent recomputation could not be completed, so the reversed order is unconfirmed"
        elif indep:
            why = f"the second recomputation is not independent: {indep}"
        elif second["status"] != REVERSED:
            why = f"a second recomputation did not confirm the reversed order ({second['detail']})"
        else:
            r["confirmed_by"] = {"values": second.get("values"), "file": c.get("file"), "method": c.get("method")}
            continue
        r["aligned"] = False
        r["alignment_issues"] = (r.get("alignment_issues") or []) + [why]
