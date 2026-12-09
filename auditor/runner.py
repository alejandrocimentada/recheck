"""Orchestration. Every step is wrapped: a failure is recorded and the paper's review continues.
A dossier is ALWAYS written for every paper."""
from __future__ import annotations

import asyncio
import json
import time
import traceback
from pathlib import Path

from . import config
from .claims import extract_claims
from .collection import render_md as render_collection, summarize
from .analysis import analyse
from .dossier import build, finalize_text, guard_model_text
from .errata import read_errata
from .fetch import fetch_cited, source_unchanged
from .figures import read_figures
from .forensic import run_checks
from .inference import check_inference, confirm_flaws
from .ingest import ingest, render_page_png
from .ledger import Ledger
from .progress import report as progress_report
from .llm import call_json
from .reproduce import reproduce
from .schemas import BaseModel
from .verdict import decide


class OCROut(BaseModel):
    text: str


async def _ocr(S: dict, ledger) -> None:
    """Vision fallback for scanned pages (no text layer)."""
    ing = S["ing"]
    todo = [(d, pg) for d in ing["docs"] + ing.get("corrections", []) for pg in d["pages"]
            if pg.get("needs_ocr")][: config.MAX_OCR_PAGES]
    S["ocr_pages"] = []

    async def one(d, pg):
        img = render_page_png(Path(ing["folder"]) / d["doc"], pg["page"], zoom=2.0)
        out = await call_json("Transcribe all text on this page exactly, in reading order. Keep numbers and symbols exactly.",
                              OCROut, step="0_ocr", ledger=ledger, images=[img], tier="cheap")
        pg["text"], pg["ocr"] = out.text, True
        S["ocr_pages"].append(f"{d['doc']} p.{pg['page']}")

    await asyncio.gather(*(one(d, pg) for d, pg in todo))


async def _step(S: dict, ledger: Ledger, name: str, fn, *args) -> bool:
    t0 = time.time()
    ok = False
    try:
        res = fn(S, *args) if not asyncio.iscoroutinefunction(fn) else await asyncio.wait_for(fn(S, *args), config.STEP_TIMEOUT_S)
        ok = True if res is None else bool(res)
        return ok
    except Exception as e:  # noqa: BLE001
        S["failures"].append({"step": name, "error": f"{type(e).__name__}: {str(e)[:300]}"})
        S.setdefault("tracebacks", []).append(traceback.format_exc()[-2000:])
        return False
    finally:
        ledger.step_seconds[name] = round(time.time() - t0, 2)
        progress_report(S, name, ok, time.time() - t0)


def _checks(S):
    S["checks"] = run_checks(S.get("numbers", []), S.get("plan"))


def _decide(S):
    decide(S)


async def _inference_then_confirm(S: dict, ledger: Ledger) -> None:
    if await _step(S, ledger, "7_inference", check_inference, ledger):
        await _step(S, ledger, "7_confirm_flaw", confirm_flaws, ledger)
        # if the confirmation step itself crashed, no flag may stand unconfirmed as serious
        from .inference import apply_confirmation
        apply_confirmation(S.get("inference") or {}, {})


async def review_paper(folder: Path, out_dir: Path) -> dict:
    pid = folder.name
    ledger = Ledger(pid)
    S: dict = {"paper_id": pid, "failures": [], "claims": [], "numbers": [], "checks": [], "runs": []}
    out = out_dir / pid
    out.mkdir(parents=True, exist_ok=True)

    def _ingest(S):
        S["ing"] = ingest(folder)
    ok = await _step(S, ledger, "0_ingest", _ingest)
    if not ok:
        S["ing"] = {"folder": str(folder), "main_pdf": None, "docs": [], "inventory": [], "excluded": [], "corrections": [], "readme_text": ""}
    await _step(S, ledger, "0_ocr", _ocr, ledger)

    async def _fetch(S):
        await asyncio.to_thread(fetch_cited, S)
    await _step(S, ledger, "0b_fetch", _fetch)
    claims_ok = await _step(S, ledger, "1_claims", extract_claims, ledger)
    if not claims_ok:
        # Every later step depends on the claims: retry once after a pause (the model may be overloaded).
        await asyncio.sleep(15)
        claims_ok = await _step(S, ledger, "1_claims_retry", extract_claims, ledger)
        if claims_ok:
            S["failures"] = [f for f in S["failures"] if f["step"] != "1_claims"]
            S.setdefault("recovered", []).append("1_claims succeeded on retry")
    if claims_ok:
        analysed = await _step(S, ledger, "3_5_analysis", analyse, ledger)
        if not analysed:   # regex numbers still give consistency checks without the model
            from .numbers import regex_numbers
            S["numbers"] = regex_numbers(S["ing"])
            for i, x in enumerate(S["numbers"], 1):
                x["id"] = f"N{i}"
        await _step(S, ledger, "4_checks", _checks)
        await asyncio.gather(
            _step(S, ledger, "1b_errata", read_errata, ledger),
            _step(S, ledger, "6_reproduce", reproduce, ledger),
            _inference_then_confirm(S, ledger),
            _step(S, ledger, "8_figures", read_figures, ledger),
        )
    await _step(S, ledger, "8b_number_guard", guard_model_text)
    await _step(S, ledger, "9_verdict", _decide)
    await _step(S, ledger, "10_text", finalize_text)
    if S["ing"].get("source_folder"):   # steps ran on a working copy: the original folder must be untouched too
        S["inputs_unchanged"] = S.get("inputs_unchanged", True) and source_unchanged(S["ing"])

    try:
        dj, md = build(S, ledger.to_dict())
    except Exception as e:  # noqa: BLE001  last-resort minimal dossier: never leave a paper without a review
        S["failures"].append({"step": "10_dossier", "error": str(e)[:300]})
        dj = {"paper_id": pid, "error": "dossier build failed", "failures": S["failures"], "ledger": ledger.to_dict()}
        md = minimal_md(pid, S)
    dj["ledger"] = ledger.to_dict()
    (out / "dossier.json").write_text(json.dumps(dj, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    (out / "dossier.md").write_text(md, encoding="utf-8")
    (out / "ledger.json").write_text(json.dumps(ledger.to_dict(), indent=2), encoding="utf-8")
    rec = {k: S.get(k) for k in ("claim_pages", "recovered", "claims", "claims_dropped", "claims_over_limit", "application_claims", "fetch", "errata", "datasets", "numbers", "checks", "plan", "targets", "comparisons", "runs", "comparison_runs",
                                 "repro_log", "inference", "figures", "verdicts", "problems", "number_guard_removed", "failures", "tracebacks")}
    (out / "records.json").write_text(json.dumps(rec, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    S["ledger"] = ledger.to_dict()
    if config.PROGRESS:
        print(f"  [{pid}] Dossier written: {out / 'dossier.md'}", flush=True)
    return S


def minimal_md(pid: str, S: dict) -> str:
    sec = ["1. Summary", "2. Main claims", "3. Evidence check", "4. Data and code check",
           "5. Reporting gaps and missing information", "6. Questions for the authors", "7. Recommendation"]
    body = "\n\n".join(f"## {s}\n\n_Not available: the review pipeline failed (see section 4)._" for s in sec)
    fails = "\n".join(f"- {f['step']}: {f['error']}" for f in S.get("failures", []))
    return f"# Review dossier: {pid}\n\n{body}\n\nPipeline failures:\n{fails}\n\nRecommendation: **Not determined (review incomplete)** · confidence **Low**\n"


def find_papers(root: Path) -> list[Path]:
    """A folder with a PDF at top level is one paper; otherwise each subfolder is a paper."""
    if any(p.suffix.lower() == ".pdf" for p in root.iterdir() if p.is_file()):
        return [root]
    return sorted(p for p in root.iterdir() if p.is_dir() and any(q.suffix.lower() == ".pdf" for q in p.rglob("*.pdf")))


async def run(root: Path, out_dir: Path, parallel_papers: int = config.PARALLEL_PAPERS) -> None:
    papers = find_papers(root)
    if not papers:
        raise SystemExit(f"No paper folders (with a PDF) found under {root}")
    out_dir.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(parallel_papers)
    t0 = time.time()

    async def one(p):
        async with sem:
            print(f"[recheck] reviewing {p.name} ...", flush=True)
            S = await review_paper(p, out_dir)
            lg = S["ledger"]
            print(f"[recheck] {p.name}: {len(S.get('claims', []))} claims, {lg['llm_calls']} calls, "
                  f"{lg['wall_seconds']} s, ~${lg['estimated_cost_usd']}, failures: {len(S['failures'])}", flush=True)
            return S

    states = await asyncio.gather(*(one(p) for p in papers))
    cl = Ledger("collection")
    try:
        c = await summarize(states, cl)
    except Exception as e:  # noqa: BLE001
        c = {"papers": [], "shared_data": [], "conflicts": [], "further_evidence": [], "error": str(e)[:300]}
    c["ledger"] = cl.to_dict()
    (out_dir / "collection_summary.json").write_text(json.dumps(c, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    (out_dir / "collection_summary.md").write_text(render_collection(c, states), encoding="utf-8")
    total = {
        "papers": len(states), "wall_seconds_total": round(time.time() - t0, 1),
        "llm_calls": sum(S["ledger"]["llm_calls"] for S in states) + cl.calls,
        "estimated_cost_usd": (None if any(S["ledger"]["estimated_cost_usd"] is None for S in states) or cl.cost_usd() is None
                               else round(sum(S["ledger"]["estimated_cost_usd"] for S in states) + cl.cost_usd(), 4)),
        "per_paper": [S["ledger"] for S in states], "collection": cl.to_dict(),
    }
    (out_dir / "ledger.json").write_text(json.dumps(total, indent=2), encoding="utf-8")
    print(f"[recheck] done: {len(states)} papers in {total['wall_seconds_total']} s, ~${total['estimated_cost_usd']}. Output: {out_dir}")
