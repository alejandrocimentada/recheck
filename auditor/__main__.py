"""Recheck: recheck run <papers_dir_or_one_paper> [--out outputs] [--progress]  (or: python -m auditor run ...)"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path


def load_env() -> None:
    """Keys from .env: first in the current folder, then in the Recheck checkout. Variables already set win."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for f in (Path.cwd() / ".env", Path(__file__).resolve().parents[1] / ".env"):
        if f.is_file():
            load_dotenv(f, override=False)


def main() -> None:
    ap = argparse.ArgumentParser(prog="recheck", description="Recheck: reproducibility auditor for scientific papers")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="review one paper folder or a folder of paper folders")
    r.add_argument("path", type=Path)
    r.add_argument("--out", type=Path, default=Path("outputs"))
    r.add_argument("--parallel-papers", type=int, default=None,
                   help="papers reviewed at the same time (default 1, env AUDITOR_PARALLEL_PAPERS; raise with paid keys)")
    r.add_argument("--progress", action="store_true",
                   help="print one plain-English line per step as it finishes (display only; results unchanged)")
    args = ap.parse_args()
    load_env()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from . import config
    from .runner import run
    if args.progress:
        config.PROGRESS = True
    need = {"anthropic": config.ANTHROPIC_API_KEY_ENV, "gemini": config.API_KEY_ENV}.get(config.PROVIDER)
    if need and not os.environ.get(need) and not config.DEV_CACHE_ONLY:
        sys.exit(f"recheck: {need} is not set. Copy .env.example to .env and add your key "
                 f"(or set the environment variable), then run again.")
    if not args.path.exists():
        sys.exit(f"recheck: folder not found: {args.path}")
    if config.DEV_CACHE:
        print("[recheck] DEV CACHE ON: model answers may be reused; time/cost in the ledger are NOT valid measurements.")
    asyncio.run(run(args.path.resolve(), args.out.resolve(), args.parallel_papers or config.PARALLEL_PAPERS))


if __name__ == "__main__":
    main()
