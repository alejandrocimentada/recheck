"""Step 0: read the paper folder. Per-page text, file inventory, data profiles, excluded documents.

Nothing here knows about specific papers: files are classified by extension and content only.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from . import config

DATA_EXT = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls", ".json", ".rda", ".rdata", ".rds",
            ".parquet", ".feather", ".sav", ".dta", ".sas7bdat", ".xpt", ".h5", ".hdf5", ".mat", ".xml", ".zip", ".gz",
            ".tab", ".dat"}
CODE_EXT = {".py", ".r", ".ipynb", ".rmd", ".qmd", ".m", ".jl", ".sh", ".do", ".sas", ".stan", ".c", ".cpp",
            ".java", ".js", ".ts", ".go", ".rs", ".f90", ".pl", ".sql"}
DOC_EXT = {".pdf", ".md", ".rd", ".docx", ".doc", ".html", ".htm", ".rtf"}

# Corrections/errata IN the paper folder are evidence (rule 5a; organizers' answer, 8 Dec). They are kept apart from
# the paper's own text (ing["corrections"]) and read only by the errata step. AUDITOR_USE_CORRECTIONS=0 excludes them,
# to measure whether the system catches those errors on its own.
# Retraction notices, expressions of concern, commentaries, replies and peer reviews stay excluded.
CORRECTION_NAME = re.compile(r"correct|errat|corrigend", re.I)
CORRECTION_HEAD = re.compile(r"^(author\s+correction|publisher\s+correction|correction|erratum|corrigendum)\b", re.I)
EXCLUDE_NAME = re.compile(r"correct|errat|retract|corrigend|expression[_\- ]of[_\- ]concern|commentary|reply|rebuttal|peer[_\- ]?review|referee", re.I)
EXCLUDE_TEXT = re.compile(
    r"^\W*(author\s+correction|correction|erratum|corrigendum|retraction|retracted|expression of concern|publisher correction)\b",
    re.I | re.M,
)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def classify(path: Path) -> str:
    ext = path.suffix.lower()
    name = path.name.lower()
    if name in ("readme.md", "readme.txt", "readme"):
        return "readme"
    if ext in CODE_EXT:
        return "code"
    if ext in DOC_EXT:
        return "document"
    if ext in DATA_EXT:
        return "data"
    if name in ("description", "license", "namespace"):
        return "document"
    return "other"


# ---------------------------------------------------------------- PDFs

CITATION_LINE = re.compile(r"\b(?:1[89]|20)\d{2}\s*;\s*\d|\bPMID\b|\bdoi\s*:|\bet al\b", re.I)
LIST_LABEL = re.compile(r"[A-Z]?\d{1,4}[.)]?|\[\d{1,4}\]")


def _first_text(pdf_path: Path, chars: int = 800) -> str:
    import pymupdf
    try:
        with pymupdf.open(pdf_path) as d:
            return (d[0].get_text() if d.page_count else "")[:chars]
    except Exception:  # noqa: BLE001
        return ""


def _notice_heading(pdf_path: Path) -> str | None:
    """The first-page heading line that marks a correction/erratum/retraction notice, if any."""
    # A main paper may mention 'correction' in its body; only the first lines count.
    lines = _first_text(pdf_path).splitlines()[:12]
    for i, line in enumerate(lines):
        if not EXCLUDE_TEXT.search(line):
            continue
        prev = lines[i - 1].strip() if i else ""
        if CITATION_LINE.search(line) or LIST_LABEL.fullmatch(prev):
            continue        # an entry of a reference list that cites an erratum, not a heading
        return line.strip(" \t\W")
    return None


def is_excluded_doc(rel: str, pdf_path: Path) -> str | None:
    """Return a reason if this document is a correction/erratum/retraction/comment notice, not the paper or a supplement."""
    if EXCLUDE_NAME.search(Path(rel).stem):
        return f"file name '{Path(rel).name}' indicates a correction/erratum/comment"
    if _notice_heading(pdf_path):
        return "first page is headed as a correction/erratum/retraction"
    return None


def notice_kind(rel: str, pdf_path: Path) -> tuple[str | None, str | None]:
    """('correction', reason) for an author/publisher correction or erratum; ('excluded', reason) for other notices
    (retraction, expression of concern, commentary, reply, peer review); (None, None) for the paper or a supplement."""
    reason = is_excluded_doc(rel, pdf_path)
    if not reason:
        return None, None
    stem = Path(rel).stem
    other = re.search(r"retract|concern|commentary|reply|rebuttal|review|referee", stem, re.I)
    head = _notice_heading(pdf_path) or ""
    if (CORRECTION_NAME.search(stem) and not other) or CORRECTION_HEAD.match(head):
        return "correction", reason
    return "excluded", reason + " (rule 5b: others' assessments are never evidence)"


def read_pdf_pages(pdf_path: Path) -> list[dict]:
    """Text per page. Pages with little text but images are flagged for OCR (vision fallback)."""
    import pymupdf
    pages = []
    from .glyphs import page_text, symbol_map
    with pymupdf.open(pdf_path) as d:
        try:
            smap = symbol_map(d)       # minus / plus-minus drawn by unmapped symbol fonts ('20.2260.15')
        except Exception:  # noqa: BLE001
            smap = {}
        for i, p in enumerate(d):
            text = page_text(p, smap) or ""
            needs_ocr = len(text.strip()) < config.OCR_MIN_CHARS and len(p.get_images()) > 0
            pages.append({"page": i + 1, "text": text, "ocr": False, "needs_ocr": needs_ocr})
    return pages


def render_page_png(pdf_path: Path, page_no: int, zoom: float = 1.6) -> bytes:
    import pymupdf
    with pymupdf.open(pdf_path) as d:
        pix = d[page_no - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
        return pix.tobytes("png")


def pick_main_pdf(pdfs: list[Path], folder: Path) -> Path | None:
    """The paper: a PDF named like 'paper'/'main'/'article', else the largest top-level PDF, else largest overall."""
    if not pdfs:
        return None
    for p in pdfs:
        if p.parent == folder and re.search(r"^(paper|main|article|manuscript)", p.stem, re.I):
            return p
    top = [p for p in pdfs if p.parent == folder] or pdfs
    return max(top, key=lambda p: p.stat().st_size)


# ---------------------------------------------------------------- data profiles

def _header_row(df) -> int:
    """First row where most cells are non-empty strings (tables often start with a title row)."""
    for i in range(min(len(df), 15)):
        row = df.iloc[i]
        filled = row.notna().sum()
        strs = sum(isinstance(v, str) for v in row)
        if filled >= max(2, 0.6 * len(row)) and strs >= 0.6 * filled:
            return i
    return 0


SMALL_TABLE_ROWS = 30


def _sample(df) -> list[list[str]]:
    """Rows shown to the model: a small table (summary tables, one row per group) in full, so every row label is
    visible; otherwise the first 3 rows."""
    rows = df if len(df) <= SMALL_TABLE_ROWS else df.head(3)
    return rows.astype(str).values.tolist()


def _profile_frame(df_raw, name: str) -> dict:
    import pandas as pd
    title = None
    if len(df_raw) and df_raw.iloc[0].notna().sum() == 1 and isinstance(df_raw.iloc[0].dropna().iloc[0], str):
        title = str(df_raw.iloc[0].dropna().iloc[0])[:300]
    h = _header_row(df_raw)
    cols = [str(c) for c in df_raw.iloc[h].tolist()] if len(df_raw) else []
    body = df_raw.iloc[h + 1:]
    sample = _sample(body)
    return {
        "name": name,
        "title_row": title,
        "header_row_index": int(h),
        "n_rows": int(len(body)),
        "n_cols": int(df_raw.shape[1]),
        "columns": cols[:80],
        "sample_rows": [[str(c)[:40] for c in r[:20]] for r in sample],
    }


def read_stats_file(path: Path):
    """SAS (.sas7bdat, .xpt) and Stata (.dta) files, read with pandas. Raises if the file cannot be read whole."""
    import pandas as pd
    ext = path.suffix.lower()
    if ext == ".dta":
        return pd.read_stata(path)
    return pd.read_sas(path, format="sas7bdat" if ext == ".sas7bdat" else "xport", encoding="latin-1")


def profile_data_file(path: Path) -> dict:
    """Generic profile of a data file. Big files are sampled. Errors are returned, never raised."""
    import pandas as pd
    ext = path.suffix.lower()
    size = path.stat().st_size
    sampled = size > config.MAX_FILE_BYTES_FULL
    nrows = config.SAMPLE_ROWS if sampled else None
    prof: dict = {"size_bytes": size, "sampled": sampled, "tables": []}
    try:
        if ext in (".csv", ".tsv", ".txt", ".tab", ".dat"):
            sep = "\t" if ext in (".tsv", ".tab") else None
            df = pd.read_csv(path, sep=sep, engine="python", header=None, nrows=nrows, on_bad_lines="skip")
            prof["tables"].append(_profile_frame(df, path.name))
        elif ext in (".xlsx", ".xlsm", ".xls"):
            xl = pd.ExcelFile(path)
            for s in xl.sheet_names:
                try:  # one bad sheet must not hide the others
                    df = xl.parse(s, header=None, nrows=nrows)
                    prof["tables"].append(_profile_frame(df, s))
                except Exception as e:  # noqa: BLE001
                    prof.setdefault("sheet_errors", []).append(f"{s}: {type(e).__name__}: {str(e)[:120]}")
        elif ext in (".rda", ".rdata", ".rds"):
            import pyreadr
            res = pyreadr.read_r(str(path))
            for k, v in res.items():
                prof["tables"].append({
                    "name": k, "n_rows": int(len(v)), "n_cols": int(v.shape[1]),
                    "columns": [str(c) for c in v.columns][:80],
                    "sample_rows": _sample(v),
                    "header_row_index": None, "title_row": None,
                })
        elif ext == ".json" and sampled:
            prof["unreadable"] = f"JSON file too large to load whole ({size // 2**20} MB); not profiled"
        elif ext == ".json":
            import json
            with open(path, encoding="utf-8") as f:
                obj = json.load(f)
            prof["json_type"] = type(obj).__name__
            prof["json_keys"] = list(obj)[:50] if isinstance(obj, dict) else None
        elif ext in (".sas7bdat", ".xpt", ".dta"):
            df = read_stats_file(path)
            prof["tables"].append({"name": path.name, "n_rows": len(df), "n_cols": df.shape[1],
                                   "columns": [str(c) for c in df.columns][:80],
                                   "sample_rows": _sample(df),
                                   "header_row_index": 0, "title_row": None})
        elif ext in (".parquet", ".feather"):
            df = pd.read_parquet(path) if ext == ".parquet" else pd.read_feather(path)
            prof["tables"].append({"name": path.name, "n_rows": len(df), "n_cols": df.shape[1],
                                   "columns": [str(c) for c in df.columns][:80],
                                   "sample_rows": _sample(df),
                                   "header_row_index": 0, "title_row": None})
        else:
            prof["unreadable"] = f"format '{ext}' is not parsed by this system"
    except Exception as e:  # noqa: BLE001
        prof["error"] = f"{type(e).__name__}: {str(e)[:200]}"
    return prof


# ---------------------------------------------------------------- main entry

def ingest(folder: Path) -> dict:
    folder = Path(folder)
    files = sorted(p for p in folder.rglob("*") if p.is_file() and not p.name.startswith("."))
    inventory, excluded, docs, corrections = [], [], [], []
    pdfs, corr_pdfs = [], []
    for p in files:
        rel = p.relative_to(folder).as_posix()
        kind = classify(p)
        entry = {"path": rel, "kind": kind, "size_bytes": p.stat().st_size, "sha256": sha256(p)}
        if p.suffix.lower() == ".pdf":
            kind_, reason = notice_kind(rel, p)
            if kind_ == "correction" and config.USE_CORRECTIONS:
                entry["correction"] = reason
                corr_pdfs.append(p)
            elif kind_:
                if kind_ == "correction":
                    reason += " (excluded by the AUDITOR_USE_CORRECTIONS=0 setting)"
                excluded.append({"path": rel, "reason": reason})
                entry["excluded"] = reason
            else:
                pdfs.append(p)
        inventory.append(entry)

    main = pick_main_pdf(pdfs, folder)
    for p in pdfs:
        rel = p.relative_to(folder).as_posix()
        try:
            pages = read_pdf_pages(p)
            docs.append({"doc": rel, "role": "paper" if p == main else "supplement", "pages": pages})
        except Exception as e:  # noqa: BLE001
            docs.append({"doc": rel, "role": "paper" if p == main else "supplement", "pages": [],
                         "error": f"{type(e).__name__}: {e}"})
    docs.sort(key=lambda d: d["role"] != "paper")
    for p in corr_pdfs:   # kept apart from the paper's text; read only by the errata step
        rel = p.relative_to(folder).as_posix()
        try:
            corrections.append({"doc": rel, "role": "correction", "pages": read_pdf_pages(p)})
        except Exception as e:  # noqa: BLE001
            corrections.append({"doc": rel, "role": "correction", "pages": [], "error": f"{type(e).__name__}: {e}"})

    for entry in inventory:
        if entry["kind"] == "data":
            entry["profile"] = profile_data_file(folder / entry["path"])

    readme = next((folder / e["path"] for e in inventory if e["kind"] == "readme"), None)
    readme_text = readme.read_text(encoding="utf-8", errors="replace")[:6000] if readme else ""
    return {
        "folder": str(folder),
        "main_pdf": main.relative_to(folder).as_posix() if main else None,
        "docs": docs,
        "inventory": inventory,
        "excluded": excluded,
        "corrections": corrections,
        "readme_text": readme_text,
    }


def paper_text(ing: dict, role: str | None = "paper", max_chars: int | None = None) -> str:
    """Full text with page markers, used in prompts so the model can cite pages."""
    out = []
    for d in ing["docs"]:
        if role and d["role"] != role:
            continue
        for pg in d["pages"]:
            out.append(f"\n[[DOC {d['doc']} | PAGE {pg['page']}]]\n{pg['text']}")
    s = "".join(out)
    return s[:max_chars] if max_chars else s


_REF_LINE = re.compile(r"\bet al\b|^\s*\d{1,3}\.\s|^\s*\[\d{1,3}\]|\b(19|20)\d{2}[;,)]\s*\d|doi:|\bJ\.\s|\bvol\.", re.I)


def _looks_like_references(text: str) -> bool:
    lines = [l for l in text.splitlines() if l.strip()]
    if len(lines) < 8:
        return False
    hits = sum(bool(_REF_LINE.search(l)) for l in lines)
    return hits / len(lines) >= 0.25


KEY_HEADINGS = ("abstract", "summary", "results", "conclusion", "conclusions", "discussion", "findings",
                "interpretation", "significance", "keyfindings", "mainfindings")


def key_pages(ing: dict, max_chars: int = 90_000) -> tuple[str, list[int], str]:
    """Pages of the main paper most likely to hold its main claims: pages 1-2, plus pages where an
    Abstract/Summary/Results/Conclusion/Discussion heading starts (and the page after a conclusion/discussion).
    Section names vary by field: if none is found, fall back to the first 2 and last 2 pages.
    Returns (text with page markers, pages used, how they were chosen)."""
    paper = next((d for d in ing["docs"] if d["role"] == "paper"), None)
    if not paper or not paper["pages"]:
        return "", [], "no paper text"
    n = len(paper["pages"])
    chosen, found = {1, 2} & set(range(1, n + 1)), False
    for pg in paper["pages"]:
        for line in pg["text"].splitlines():
            key = re.sub(r"[^a-z]", "", line.lower())
            if 0 < len(key) <= 30 and any(key == h or key.startswith(h) and len(key) <= len(h) + 12 for h in KEY_HEADINGS):
                chosen.add(pg["page"])
                if pg["page"] > 2:
                    found = True
                if key.startswith(("conclusion", "discussion", "interpretation")) and pg["page"] < n:
                    chosen.add(pg["page"] + 1)
                break
    how = "section headings"
    if not found:
        # last 2 pages with real prose: skip reference lists and figure/table-only pages
        content = [pg["page"] for pg in paper["pages"]
                   if pg["page"] > 2 and len(pg["text"]) >= 1500 and not _looks_like_references(pg["text"])]
        chosen |= set(content[-2:])
        how = "first and last pages (no section headings found)"
    out, used = [], []
    for pg in paper["pages"]:
        if pg["page"] in chosen:
            block = f"\n[[DOC {paper['doc']} | PAGE {pg['page']}]]\n{pg['text']}"
            if sum(len(b) for b in out) + len(block) > max_chars:
                break
            out.append(block)
            used.append(pg["page"])
    return "".join(out), used, how
