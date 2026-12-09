"""Input files the authors' code reads but that nobody provides (report-only).

The scripts in the folder and the downloaded code (R, R Markdown / Quarto, Python, Jupyter, Stata, MATLAB, Julia)
are READ as text, never run. A data file named as a string literal in a read call (read.csv, readRDS, load,
pd.read_*, np.load, open(...) for reading, Stata `use`, MATLAB readtable...) that is in neither the folder nor the
downloaded files becomes a reporting gap and a question for the authors, cited by script and line.
A file that some script in the folder writes is an intermediate product, not a missing input.
Nothing here changes a verdict or the recommendation: it runs after both are decided.
"""
from __future__ import annotations

import json
import re
import urllib.parse
from pathlib import Path, PurePosixPath

CODE_LANG = {".r": "r", ".rmd": "rmd", ".qmd": "rmd", ".py": "py", ".ipynb": "ipynb", ".do": "stata", ".m": "matlab",
             ".jl": "julia"}
DATA_EXT = re.compile(r"\.(csv|tsv|txt|tab|dat|xlsx?|xlsm|rds|rda|rdata|sav|por|dta|sas7bdat|xpt|parquet|feather|"
                      r"json|mat|h5|hdf5|nc|pkl|pickle|npy|npz|fst|arrow)(\.gz|\.zip|\.bz2)?$", re.I)
def _q(n: int) -> str:
    """A string literal whose opening quote is capture group n of the whole pattern."""
    return r"""(["'])([^"'\n]{1,240}?)\%d""" % n


_Q = _q(1)   # a string literal on its own

# read calls: the first string-literal argument (or the named file argument) is the input
_READ_FUNCS = (
    # R
    r"read\.csv2?|read\.table|read\.delim2?|read\.xlsx|read\.spss|read\.dta|read_csv2?|read_tsv|read_delim|"
    r"read_table2?|read_excel|read_xlsx|read_xls|read_sav|read_dta|read_sas|read_xpt|read_spss|read_rds|readRDS|"
    r"readxl::read_excel|haven::read_\w+|readr::read_\w+|data\.table::fread|fread|vroom|vroom::vroom|rio::import|"
    r"import|load|read_feather|read_parquet|arrow::read_\w+|fst::read_fst|read_fst|read\.fst|"
    # Python
    r"(?:pd|pandas)\.read_\w+|(?:np|numpy)\.(?:load|loadtxt|genfromtxt)|scipy\.io\.loadmat|loadmat|"
    r"h5py\.File|(?:xr|xarray)\.open_dataset|pickle\.load|joblib\.load|"
    # MATLAB, Julia
    r"readtable|readmatrix|readcell|csvread|xlsread|dlmread|CSV\.read|CSV\.File"
)
_READ = re.compile(r"(?<![\w.$])(" + _READ_FUNCS + r")\s*\(\s*(?:(?:file|filepath_or_buffer|path|fname|filename)"
                   r"\s*=\s*)?" + _q(2))
# Python open(): reading unless the mode says write/append
_OPEN = re.compile(r"(?<![\w.])open\s*\(\s*" + _q(1) + r"(?:\s*,\s*(?:mode\s*=\s*)?([\"'])([^\"']*)\3)?")
# Stata: `use "x.dta"`, `use x`, and `using x.dta` after use/merge/append/import/insheet/infile/joinby
_STATA_USING = re.compile(r"^\s*(?:use|merge|append|joinby|cross|import\s+\w+|insheet|infile)\b[^\n]*?\busing\s+"
                          r"(?:\"([^\"\n]+)\"|([^\s,]+))", re.I)
_STATA_USE = re.compile(r"^\s*use\s+(?:\"([^\"\n]+)\"|([^\s,]+))", re.I)
# MATLAB command syntax: load data.mat
_MATLAB_CMD = re.compile(r"^\s*load\s+([\w.\-/\\]+\.mat)\b")

# write calls: files the code itself produces
_WRITE = re.compile(
    r"(?<![\w.$])(?:write\.csv2?|write\.table|write_csv2?|write_tsv|write_delim|write_rds|saveRDS|save|fwrite|"
    r"write_xlsx|write\.xlsx|writexl::write_xlsx|write_sav|write_dta|write_feather|write_parquet|write_fst|"
    r"export|ggsave|\w+\.to_\w+|(?:np|numpy)\.(?:save|savez|savetxt)|savemat|writetable|writematrix|csvwrite|"
    r"xlswrite|CSV\.write)\s*\(([^\n]*)")
_WRITE_STATA = re.compile(r"^\s*(?:save|export\s+delimited|outsheet)\s+(?:using\s+)?(?:\"([^\"\n]+)\"|(\S+))", re.I)
_LITERAL = re.compile(_Q)


def _code_lines(path: Path, lang: str) -> list[tuple[str, int, str]]:
    """(location label, line number, code line) for the executable lines of a script. Comments and the prose of
    R Markdown are skipped; notebook lines are numbered within their cell."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    out = []
    if lang == "ipynb":
        try:
            nb = json.loads(raw)
        except ValueError:
            return []
        for ci, cell in enumerate(nb.get("cells", []), 1):
            if cell.get("cell_type") != "code":
                continue
            src = cell.get("source", "")
            src = "".join(src) if isinstance(src, list) else src
            for li, line in enumerate(src.splitlines(), 1):
                out.append((f"cell {ci}, line {li}", li, line))
        return [x for x in out if not x[2].lstrip().startswith(("#", "!", "%"))]
    in_chunk = lang != "rmd"
    for n, line in enumerate(raw.splitlines(), 1):
        s = line.strip()
        if lang == "rmd":
            if re.match(r"^```+\s*\{", s):
                in_chunk = True
                continue
            if s.startswith("```"):
                in_chunk = False
                continue
        if not in_chunk:
            continue
        if (lang in ("r", "rmd", "py", "julia") and s.startswith("#")) or (lang == "stata" and s.startswith(("*", "//"))) \
                or (lang == "matlab" and s.startswith("%")):
            continue
        out.append((f"line {n}", n, line))
    return out


def _is_file_literal(s: str) -> bool:
    s = s.strip()
    return bool(s) and "://" not in s and not s.startswith(("~", "$")) and "{" not in s and bool(DATA_EXT.search(s))


def _base(s: str) -> str:
    return PurePosixPath(s.replace("\\", "/")).name.lower()


def scan_script(path: Path, rel: str) -> tuple[list[dict], set[str]]:
    """Reads: [{script, where, line, function, file, code}]; writes: base names the script produces."""
    lang = CODE_LANG.get(path.suffix.lower())
    if not lang:
        return [], set()
    reads, writes = [], set()
    for where, n, line in _code_lines(path, lang):
        code = line.split(" #")[0] if lang in ("r", "rmd", "py", "julia") else line
        hits = []
        for m in _READ.finditer(code):
            hits.append((m.group(1), m.group(3)))
        for m in _OPEN.finditer(code):
            mode = (m.group(4) or "r").lower()
            if not any(c in mode for c in "wax+"):
                hits.append(("open", m.group(2)))
        if lang == "stata":
            m = _STATA_USING.match(code) or _STATA_USE.match(code)
            if m:
                f = m.group(1) or m.group(2)
                hits.append((code.split()[0], f if "." in PurePosixPath(f.replace("\\", "/")).name else f + ".dta"))
        if lang == "matlab":
            m = _MATLAB_CMD.match(code)
            if m:
                hits.append(("load", m.group(1)))
        for fn, f in hits:
            if _is_file_literal(f):
                reads.append({"script": rel, "where": where, "line": n, "function": fn, "file": f.strip(),
                              "code": line.strip()[:200]})
        for m in _WRITE.finditer(code):
            for q in _LITERAL.finditer(m.group(1)):
                if _is_file_literal(q.group(2)):
                    writes.add(_base(q.group(2)))
        for m in _OPEN.finditer(code):
            if any(c in (m.group(4) or "r").lower() for c in "wax"):
                writes.add(_base(m.group(2)))
        if lang == "stata":
            m = _WRITE_STATA.match(code)
            if m:
                f = m.group(1) or m.group(2)
                writes.add(_base(f if "." in PurePosixPath(f.replace("\\", "/")).name else f + ".dta"))
    return reads, writes


def missing_inputs(folder: Path, inventory: list[dict]) -> list[dict]:
    """Data files read by the folder's or the downloaded code that are in neither. One entry per (script, file),
    at the first line that reads it."""
    present = set()
    for e in inventory:
        b = _base(e["path"])
        present.add(b)
        present.add(re.sub(r"\.(gz|zip|bz2)$", "", b))
    reads, writes = [], set()
    for e in inventory:
        if e.get("kind") != "code" and Path(e["path"]).suffix.lower() not in CODE_LANG:
            continue
        r, w = scan_script(folder / e["path"], e["path"])
        for x in r:
            x["source_url"] = e.get("source_url")
        reads += r
        writes |= w
    out, seen = [], set()
    for x in reads:
        b = _base(x["file"])
        key = (x["script"], b)
        if b in present or b in writes or key in seen:
            continue
        seen.add(key)
        out.append(x)
    return out


def _script_name(x: dict) -> str:
    return urllib.parse.unquote(PurePosixPath(x["script"]).name)


def missing_input_problems(S: dict) -> list[dict]:
    """Reporting gaps for missing inputs, one per missing file (all scripts that read it are cited)."""
    ing = S.get("ing") or {}
    if not ing.get("folder"):
        return []
    found = missing_inputs(Path(ing["folder"]), ing.get("inventory", []))
    S["missing_inputs"] = found
    by_file: dict[str, list] = {}
    for x in found:
        by_file.setdefault(_base(x["file"]), []).append(x)
    out = []
    for xs in by_file.values():
        first = xs[0]
        where = "; ".join(f"`{_script_name(x)}` {x['where']}" for x in xs)
        out.append({"type": "missing_input", "severity": "reporting", "file": first["file"],
                    "text": f"the authors' code reads `{first['file']}`, which is not in the folder or the cited "
                            f"repository (read at {where}). The analysis cannot be rerun without it.",
                    "quote": first["code"], "doc": first["script"], "page": None, "line": first["line"],
                    "where": first["where"], "source_url": first.get("source_url"),
                    "extra_citations": [{"doc": x["script"], "page": None, "line": x["line"], "where": x["where"],
                                         "quote": x["code"], "source_url": x.get("source_url")} for x in xs[1:]]})
    return out


def missing_input_questions(problems: list[dict]) -> list[dict]:
    qs = []
    for p in problems:
        if p.get("type") != "missing_input":
            continue
        scripts = [p] + p.get("extra_citations", [])
        where = "; ".join(f"`{PurePosixPath(s['doc']).name}` {s['where']}" for s in scripts[:3])
        qs.append({"question": f"Your code reads `{p['file']}` ({where}), but this file is not in the folder or the "
                               f"repository the paper cites. Can you share it, or say where it is archived?",
                   "citation": {"doc": p["doc"], "line": p["line"], "where": p["where"], "quote": p["quote"]}})
    return qs
