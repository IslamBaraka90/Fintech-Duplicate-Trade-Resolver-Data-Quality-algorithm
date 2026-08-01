"""Quickstart: message identity vs trade identity, and what is still missing.

Run:  python examples/quickstart.py
"""

import copy
import json
from pathlib import Path

from fintech_duplicate_resolver import (
    decision_summary,
    effective_trades,
    resolve_trades,
    trade_lineage,
    unresolved_report,
)

FIXTURE = json.loads(
    (Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "fixtures.json").read_text(encoding="utf-8")
)
EVENTS = FIXTURE["events"]

# 1) A replay is the same MESSAGE twice; a correction is the same TRADE twice.
first = next(e for e in EVENTS if e["action"] == "NEW")
replay = resolve_trades([first, copy.deepcopy(first)])
print("same event_id, identical payload:")
print(f"  {[a['decision'] for a in replay['audit']]}  -> one message, seen twice")

conflicting = resolve_trades([first, {**copy.deepcopy(first), "price": first["price"] + 1}])
print("same event_id, DIFFERENT payload:")
print(f"  {[a['decision'] for a in conflicting['audit']]}")
print("  -> the feed contradicted itself; every variant is quarantined rather than guessed")

# 2) Arrival order is not source order.
sequences = [e["sequence"] for e in EVENTS]
print(f"\narrival sequences: {sequences[:8]}...  (sorted? {sequences == sorted(sequences)})")
forward = resolve_trades(EVENTS)
backward = resolve_trades(list(reversed(copy.deepcopy(EVENTS))))
print(f"  same result from reversed arrivals: {forward['states'] == backward['states']}")

# 3) The three-way split. Dropped and quarantined are NOT the same thing.
summary = decision_summary(forward)
print(f"\n{summary['total_arrivals']} arrivals:")
print(f"  applied     {summary['applied']:>3}   changed the effective trade view")
print(f"  dropped     {summary['dropped']:>3}   duplicates and replays — a healthy feed")
print(f"  quarantined {summary['quarantined']:>3}   conflicts and rejects — someone owns this")
for decision, count in summary["by_decision"].items():
    print(f"    {decision:<28} {count}")

# 4) How did this trade reach this price?
key = forward["active"][0]["trade_key"]
lineage = trade_lineage(forward, key)
print(f"\nlineage of {key}  ({lineage['status']}, {lineage['correction_count']} correction):")
for step in lineage["steps"]:
    print(f"  seq {step['sequence']:>3}  {step['action']:<8} {step['event_id']:<6} "
          f"-> {step['price']} x {step['size']}")

# 5) The effective book.
print("\neffective trades:")
for trade in effective_trades(forward):
    print(f"  {trade['instrument_id']} {trade['trade_id']}  {trade['price']} x {trade['size']}  "
          f"({trade['version_count']} version(s), head {trade['head_event_id']})")

# 6) What is still missing — the operationally critical part.
report = unresolved_report(forward)
print(f"\nunresolved: {report['pending_count']} pending reference(s)")
for item in report["items"]:
    print(f"  {item['action']} -> ref '{item['ref_event_id']}' never arrived  "
          f"(affects a published trade: {item['affects_effective_trade']})")
print("  -> a pending correction looks like nothing at all; only this report shows it")

# 7) A pending correction on a LIVE trade is the alert condition.
rows = copy.deepcopy(EVENTS)
active_new = next(e for e in rows if e["action"] == "NEW" and e["trade_id"] == key.split("|")[-1])
rows.append({**{k: v for k, v in active_new.items() if k not in {"price", "size"}},
             "event_id": "ORPHAN", "action": "CORRECT", "ref_event_id": "NEVER-ARRIVED",
             "sequence": 900, "price": 99.0, "size": 1})
stale = unresolved_report(resolve_trades(rows))
print(f"\nwith an orphaned correction on the live trade:")
print(f"  stale_trade_keys = {stale['stale_trade_keys']}")
print("  -> you are publishing a value you KNOW is superseded")
