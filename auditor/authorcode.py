"""Step 6a: run the code shipped in the paper folder (if any), on a TEMP COPY, with a timeout.

- Python scripts and notebooks (code cells extracted) run with this interpreter; R scripts only if Rscript exists.
- Entry points: files with a __main__ guard or named like main/run/analysis/reproduce/figure/table, else every
  top-level script (max MAX_SCRIPTS), in name order.
- Outputs (stdout tail + new small text/csv/json files) are saved so the recompute step can read them and code can
  compare them with the paper. Inputs are never modified (the run happens in a copy).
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

MAX_SCRIPTS = 4
ENTRY_NAME = re.compile(r"(main|run|analys|reproduc|figure|fig\d|table|results?)", re.I)
NOT_ENTRY = {"setup.py", "conftest.py", "noxfile.py", "fabfile.py", "manage.py", "__init__.py", "__main__.py"}
TEXT_OUT = {".csv", ".tsv", ".txt", ".json", ".md", ".log", ".out"}


def _entry_points(folder: Path, code_files: list[str]) -> list[str]:
    def score(rel: str) -> tuple:
        p = folder / rel
        try:
            src = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            src = ""
        main_guard = "__main__" in src
        return (not main_guard, not ENTRY_NAME.search(Path(rel).stem), rel.count("/"), rel)
    # install/packaging/test scaffolding is never an analysis entry point
    runnable = [c for c in code_files if Path(c).suffix.lower() in (".py", ".ipynb", ".r")
                and Path(c).name.lower() not in NOT_ENTRY]
    # skip library-like modules (imported by others) when entry points exist
    return sorted(runnable, key=score)[:MAX_SCRIPTS]


def _notebook_to_py(nb_path: Path) -> str:
    nb = json.loads(nb_path.read_text(encoding="utf-8", errors="replace"))
    cells = []
    for c in nb.get("cells", []):
        if c.get("cell_type") == "code":
            src = "".join(c.get("source", []))
            src = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith(("%", "!")))
            cells.append(src)
    return "\n\n".join(cells)


def run_author_code(folder: Path, code_files: list[str], keep_dir: Path) -> list[dict]:
    """Run each entry point in its own fresh copy. Returns one record per script."""
    results = []
    rscript = shutil.which("Rscript")
    for rel in _entry_points(folder, code_files):
        ext = Path(rel).suffix.lower()
        rec = {"file": rel, "ran": False, "returncode": None, "stdout_tail": "", "stderr_tail": "", "outputs": []}
        if ext == ".r" and not rscript:
            rec["status"] = "could not run: R (Rscript) is not installed on this machine"
            results.append(rec)
            continue
        with tempfile.TemporaryDirectory(prefix="recheck_code_") as tmp:
            work = Path(tmp) / "paper"
            shutil.copytree(folder, work)
            before = {p for p in work.rglob("*") if p.is_file()}
            target = work / rel
            if ext == ".ipynb":
                script = target.with_suffix(".recheck.py")
                script.write_text(_notebook_to_py(target), encoding="utf-8")
                cmd = [sys.executable, "-I", str(script)]
            elif ext == ".r":
                cmd = [rscript, str(target)]
            else:
                cmd = [sys.executable, "-I", str(target)]
            try:
                r = subprocess.run(cmd, cwd=target.parent, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=config.RUN_CODE_TIMEOUT_S)
                rec.update(ran=True, returncode=r.returncode, stdout_tail=r.stdout[-config.RUN_OUTPUT_CAP_CHARS:],
                           stderr_tail=r.stderr[-3000:],
                           status="ran successfully" if r.returncode == 0 else f"failed with exit code {r.returncode}")
            except subprocess.TimeoutExpired:
                rec["status"] = f"timed out after {config.RUN_CODE_TIMEOUT_S}s"
            # keep new small text outputs for the recompute step
            dest = keep_dir / re.sub(r"[^\w.-]", "_", rel)
            for p in sorted({p for p in work.rglob("*") if p.is_file()} - before):
                if p.suffix.lower() in TEXT_OUT and p.stat().st_size <= 2_000_000 and not p.name.endswith(".recheck.py"):
                    out_rel = p.relative_to(work).as_posix()
                    (dest / out_rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, dest / out_rel)
                    rec["outputs"].append(out_rel)
            (dest).mkdir(parents=True, exist_ok=True)
            (dest / "_stdout.txt").write_text(rec["stdout_tail"], encoding="utf-8")
            rec["saved_to"] = dest.name
        results.append(rec)
    return results
