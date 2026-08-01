"""Shared fixture access. The same JSON backs the TypeScript suite."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "fixtures.json").read_text(encoding="utf-8"))
EVENTS = FIXTURE["events"]
EXPECTED_DECISIONS = FIXTURE["expected_decisions"]
EXPECTED_ACTIVE = FIXTURE["expected_active_trade_keys"]
EXPECTED_TOMBSTONES = FIXTURE["expected_tombstone_statuses"]


def events() -> list[dict]:
    return copy.deepcopy(EVENTS)


def resolve(rows: list[dict] | None = None) -> dict:
    from fintech_duplicate_resolver import resolve_trades

    return resolve_trades(events() if rows is None else rows)
