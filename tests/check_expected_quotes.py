"""Check that every quote in tests/private/expected.json (the full, unpublished reference file) appears verbatim on
its cited page (same gate as the pipeline).
Usage: python tests/check_expected_quotes.py <papers_dir>"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor.ingest import ingest  # noqa: E402
from auditor.quotes import locate  # noqa: E402

root = Path(sys.argv[1])
exp = json.loads((Path(__file__).parent / "private" / "expected.json").read_text(encoding="utf-8"))
bad = 0
for pid, p in exp["papers"].items():
    ing = ingest(root / pid)
    items = p["claims"] + [f for f in p.get("expected_flags", []) if f.get("quote")]
    for it in items:
        loc = locate(it["quote"], ing, it["doc"], it["page"])
        ok = loc is not None and loc["page"] == it["page"]
        bad += not ok
        print(("OK  " if ok else "FAIL"), pid[:12], it.get("id", it.get("type")), f"p.{it['page']}", "->", loc, "|", it["quote"][:60])
print("failures:", bad)
sys.exit(1 if bad else 0)
