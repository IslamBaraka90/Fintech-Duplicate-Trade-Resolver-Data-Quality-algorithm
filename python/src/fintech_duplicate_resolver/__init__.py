"""Fintech Duplicate-Trade Resolver — message identity vs trade lifecycle.

A trade feed delivers *messages about* trades, and the same trade arrives many
times: replayed after a reconnect, corrected later, cancelled, busted. The resolver
separates two ideas that look alike — `event_id` identifies a **message** (a repeat
is a duplicate) while `trade_id` identifies a **trade** (a NEW then a CORRECT is a
lifecycle, not a duplicate) — both scoped by source and session.

Four properties: a replay is **proved** byte-identical or every variant is
quarantined; **arrival order is not source order**, so messages replay by `sequence`;
a reference must point at the **current** version or it is rejected, and one whose
target never arrived is held as `PENDING_REFERENCE`; and **terminal is terminal** by
this package's stated `POLICY_VERSION`, not by any law of markets.

The `lineage` module reads the result: per-trade chains, a three-way decision
rollup, and the pending report that says which trades you are publishing stale.

Companion article (canonical): https://thefintechbuilder.com/market-data-engineering/cleaning-and-validation/duplicate-trade-resolver/
Catalog topic id: D01-F02-A05  (Domain D01 — Market Data Engineering / Family D01-F02 — Cleaning and Validation)
"""

from __future__ import annotations

from .core import ACTIONS, POLICY_VERSION, resolve_trades
from .lineage import (
    APPLIED_DECISIONS,
    DROPPED_DECISIONS,
    DecisionSummary,
    EffectiveTrade,
    LineageStep,
    Outcome,
    TradeLineage,
    UnresolvedItem,
    UnresolvedReport,
    decision_summary,
    effective_trades,
    outcome_of,
    trade_lineage,
    unresolved_report,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "ACTIONS",
    "POLICY_VERSION",
    "resolve_trades",
    "APPLIED_DECISIONS",
    "DROPPED_DECISIONS",
    "DecisionSummary",
    "EffectiveTrade",
    "LineageStep",
    "Outcome",
    "TradeLineage",
    "UnresolvedItem",
    "UnresolvedReport",
    "decision_summary",
    "effective_trades",
    "outcome_of",
    "trade_lineage",
    "unresolved_report",
]
