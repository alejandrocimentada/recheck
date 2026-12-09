"""Replace estimated costs in the spend log with the gateway's real billed cost (testing gateway only).

ZenMux bills asynchronously: GET https://zenmux.ai/api/v1/management/generation?id=<id> (Bearer key) returns the
real cost 3-5 minutes after a call. Usage: python tools/reconcile_spend.py [spend_log.json]
"""
import json
import os
import sys
import urllib.request
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
LOG = Path(sys.argv[1] if len(sys.argv) > 1 else ".cache/spend/anthropic_spend.json")
URL = "https://zenmux.ai/api/v1/management/generation?id={}"
KEY = os.environ.get(os.environ.get("AUDITOR_ANTHROPIC_KEY_ENV", "ZENMUX_API_KEY"), "")


def find_cost(obj):
    """The documented response carries the billed cost inside 'usage'; search it without assuming the exact nesting."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() in ("cost", "total_cost", "credits", "cost_usd") and isinstance(v, (int, float)):
                return float(v)
        for v in obj.values():
            c = find_cost(v)
            if c is not None:
                return c
    if isinstance(obj, list):
        for v in obj:
            c = find_cost(v)
            if c is not None:
                return c
    return None


log = json.loads(LOG.read_text(encoding="utf-8"))
for c in log["calls"]:
    if c.get("real_cost_usd") is not None or not c.get("id"):
        continue
    try:
        req = urllib.request.Request(URL.format(c["id"]), headers={"Authorization": f"Bearer {KEY}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
        cost = find_cost(data.get("usage", data))
        if cost is not None:
            c["real_cost_usd"] = cost
        c["billing_raw_usage"] = data.get("usage")
    except Exception as e:  # noqa: BLE001
        c["reconcile_error"] = f"{type(e).__name__}: {str(e)[:150]}"
LOG.write_text(json.dumps(log, indent=1), encoding="utf-8")
est = sum(c["estimated_cost_usd"] for c in log["calls"])
real = [c["real_cost_usd"] for c in log["calls"] if c.get("real_cost_usd") is not None]
print(f"calls {len(log['calls'])}, estimated ${est:.4f}, real billed known for {len(real)}: ${sum(real):.4f}")
for c in log["calls"]:
    print(f"  {c['time']} {c['step']:<14} est ${c['estimated_cost_usd']:.4f} real {c.get('real_cost_usd')} {c.get('reconcile_error', '')}")
