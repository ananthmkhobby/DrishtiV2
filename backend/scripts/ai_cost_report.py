"""
What scans cost, from the real attempts: python scripts/ai_cost_report.py [days=7] [database file, default dev.db]
Reads the per-scan record each attempt keeps (latency_ms_breakdown["ai"], written by app/ai_usage.py) and prints the average, the middle and the
worst scan, and which call is paying for most of it. Scans from before tracking was added have no record and are skipped.
"""
import json
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
path = sys.argv[2] if len(sys.argv) > 2 else "dev.db"
since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
rows = sqlite3.connect(path).execute(
    "select latency_ms_breakdown from practice_attempts where created_at >= ? and latency_ms_breakdown like '%\"ai\"%'", (since,)).fetchall()
costs, sites = [], defaultdict(lambda: [0, 0.0, 0])
for (raw,) in rows:
    ai = (json.loads(raw) if isinstance(raw, str) else raw or {}).get("ai") or {}
    if not ai:
        continue
    costs.append(ai["usd"])
    for k, v in ai.get("by", {}).items():
        sites[k][0] += v["calls"]; sites[k][1] += v["usd"]; sites[k][2] += v["in"]
if not costs:
    print(f"no tracked scans in the last {days} days")
    raise SystemExit
costs.sort()
n = len(costs)
print(f"{n} scans, last {days} days: average ${sum(costs) / n:.4f}, median ${costs[n // 2]:.4f}, worst ${costs[-1]:.4f}, total ${sum(costs):.2f}")
print(f"{'call site':58} {'calls/scan':>10} {'$/scan':>9} {'share':>6}")
for k, (c, usd, tin) in sorted(sites.items(), key=lambda kv: -kv[1][1]):
    print(f"{k:58} {c / n:10.1f} {usd / n:9.4f} {usd / sum(costs):6.0%}")
