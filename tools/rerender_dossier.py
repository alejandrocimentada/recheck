"""Development tool: rebuild a paper's dossier from a finished run's saved records, with NO model calls.

For a run that has no dev cache (so it cannot be replayed). It re-derives, with the current code, the verdicts,
documented problems and recommendation from records.json, and FAILS if any verdict or the recommendation differs
from the saved ones. It then adds the report-only parts (missing input files, grouped missing information, section 3
pointers) and rewrites dossier.md and dossier.json. Model text (summary, questions, explanations) is reused as saved.

    python tools/rerender_dossier.py <run_dir>/<paper_id> <working folder the run read (paper folder or fetch copy)>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor.dossier import group_missing, link_concerns, missing_info, missing_items, render_md, with_missing_input_questions  # noqa: E402
from auditor.ingest import classify  # noqa: E402
from auditor.inputs import missing_input_problems  # noqa: E402
from auditor.verdict import claim_verdict, problems, recommend  # noqa: E402

VERDICT_FIELDS = ("verdict", "label", "tier", "confidence", "inference_overall")


def main(out: Path, folder: Path) -> None:
    rec = json.loads((out / "records.json").read_text(encoding="utf-8"))
    dj = json.loads((out / "dossier.json").read_text(encoding="utf-8"))
    src = {f["path"]: f["source_url"] for r in (rec.get("fetch") or {}).get("resources", []) for f in r.get("files", [])}
    inv = [{"path": p.relative_to(folder).as_posix(), "kind": classify(p), "fetched": p.relative_to(folder).as_posix() in src,
            "source_url": src.get(p.relative_to(folder).as_posix())} for p in sorted(folder.rglob("*")) if p.is_file()]
    S = {**rec, "paper_id": dj["paper_id"], "ing": {"folder": str(folder), "inventory": inv,
                                                     "excluded": dj["data_and_code_check"].get("excluded_documents", [])}}
    S["failures"] = rec.get("failures") or []

    again = [claim_verdict(c, S) for c in S["claims"]]
    for old, new in zip(rec["verdicts"], again):
        a, b = [{k: v[k] for k in VERDICT_FIELDS} for v in (old, new)]
        if a != b:
            raise SystemExit(f"verdict changed for {old['claim_id']}: {a} -> {b}")
    S["verdicts"] = again
    probs = problems(S)
    S["problems"] = probs
    if recommend(S) != dj["recommendation"]:
        raise SystemExit(f"recommendation changed: {dj['recommendation']} -> {recommend(S)}")
    probs += missing_input_problems(S)

    link_concerns(dj, probs)
    dj["missing_information"] = missing_info(S)
    dj["missing_information_grouped"] = group_missing(missing_items(S))
    dj["questions_for_authors"] = with_missing_input_questions(
        [q for q in dj["questions_for_authors"] if not q.get("citation")], probs)
    rec["problems"], rec["missing_inputs"] = probs, S.get("missing_inputs", [])
    (out / "dossier.json").write_text(json.dumps(dj, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    (out / "dossier.md").write_text(render_md(dj), encoding="utf-8")
    (out / "records.json").write_text(json.dumps(rec, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    print(f"{dj['paper_id']}: {len(again)} verdicts and the recommendation unchanged "
          f"({dj['recommendation']['recommendation']}); {sum(p['type'] == 'missing_input' for p in probs)} missing-input gaps")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
