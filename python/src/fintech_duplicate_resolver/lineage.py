"""Reading the resolution: chains, rollups, and what is still missing.

The resolver returns everything — every arrival, every decision, every version — and
that completeness is the point. It is also unreadable without help. These four
helpers answer the questions people actually bring to a resolution result.

**"How did this trade end up at this price?"** :func:`trade_lineage` reconstructs one
trade key's chain in applied order: the ``NEW``, each ``CORRECT``, and the terminal
``CANCEL`` or ``ERROR``, with the price and size in force after each step. That is
the artifact a reconciliation break needs, and reading it out of ``versions`` by
hand is exactly the sort of thing that gets done wrong under time pressure.

**"Did anything go wrong?"** :func:`decision_summary` rolls the audit up by decision
and separates it into three groups that call for different responses: applied,
**dropped** (duplicates and replays — expected, healthy), and **quarantined**
(conflicts and rejects — a feed problem someone owns).

**"What am I still missing?"** :func:`unresolved_report` is the one that matters
operationally. A ``PENDING_REFERENCE`` is a correction whose target never arrived:
the trade you are holding is *known to be out of date* and you cannot fix it from
this batch. Silence about that is far more dangerous than a rejected message,
because a pending correction looks like nothing at all.

**"What does the book look like now?"** :func:`effective_trades` flattens the active
states into the plain rows most callers actually want, with the version depth
carried along so a heavily-corrected trade is visible as such.

Nothing here re-decides anything. The resolver owns the policy; these read it.
"""

from __future__ import annotations

from typing import Any, Iterable, Literal, Mapping, Sequence, TypedDict


Outcome = Literal["applied", "dropped", "quarantined"]

#: Decisions that changed the effective trade view.
APPLIED_DECISIONS = frozenset({"APPLY_NEW", "APPLY_CORRECTION", "APPLY_CANCEL", "APPLY_ERROR"})
#: Decisions that discarded a message on purpose. Expected on any real feed.
DROPPED_DECISIONS = frozenset({"DROP_REPLAY", "DROP_DUPLICATE_KEY"})


class LineageStep(TypedDict):
    event_id: str
    action: str
    ref_event_id: str | None
    sequence: int
    decision: str
    #: Price and size in force *after* this step, or None for a terminal action.
    price: float | None
    size: int | None
    head_before: str | None
    head_after: str | None


class TradeLineage(TypedDict):
    trade_key: str
    status: str
    steps: list[LineageStep]
    #: How many applied versions the trade went through. 1 = never corrected.
    version_count: int
    correction_count: int
    final_price: float | None
    final_size: int | None
    terminal_event_id: str | None


class DecisionSummary(TypedDict):
    total_arrivals: int
    applied: int
    dropped: int
    quarantined: int
    #: Decision code -> count, sorted by code.
    by_decision: dict[str, int]
    #: The quarantined rows, with their reasons, ready to file.
    quarantined_rows: list[Mapping[str, Any]]


class UnresolvedItem(TypedDict):
    event_key: str
    trade_key: str
    action: str
    ref_event_id: str
    #: True when the trade key has an effective state that this would have changed.
    affects_effective_trade: bool


class UnresolvedReport(TypedDict):
    pending_count: int
    #: Trade keys whose current effective value is known to be superseded.
    stale_trade_keys: list[str]
    items: list[UnresolvedItem]


class EffectiveTrade(TypedDict):
    trade_key: str
    source_id: str
    session_id: str
    instrument_id: str
    trade_id: str
    price: float
    size: int
    head_event_id: str
    version_count: int


def _result(result: Any) -> Mapping[str, Any]:
    if not isinstance(result, Mapping) or "audit" not in result or "states" not in result:
        raise TypeError("result must come from resolve_trades().")
    return result


def outcome_of(decision: str) -> Outcome:
    """Classify a decision code as applied, dropped, or quarantined.

    Dropped and quarantined are not the same thing and must never be reported
    together: a dropped replay is a healthy feed doing its job, a quarantined
    conflict is a feed contradicting itself.
    """

    if decision in APPLIED_DECISIONS:
        return "applied"
    if decision in DROPPED_DECISIONS:
        return "dropped"
    return "quarantined"


def trade_lineage(result: Mapping[str, Any], trade_key: str) -> TradeLineage:
    """Reconstruct one trade's applied chain, in order, with values at each step.

    Only *applied* versions appear — a rejected correction is in the audit, not in
    the lineage, because it never formed part of the trade's history. ``price`` and
    ``size`` are the values in force **after** each step, so the last row is the
    trade as it stands.
    """

    payload = _result(result)
    states = payload["states"]
    if trade_key not in states:
        raise KeyError(f"no trade key {trade_key!r} in this resolution")
    state = states[trade_key]

    steps: list[LineageStep] = []
    price: float | None = None
    size: int | None = None
    for version in payload.get("versions", []):
        if version.get("trade_key") != trade_key:
            continue
        if outcome_of(version["decision"]) != "applied":
            continue
        if version["action"] in {"NEW", "CORRECT"}:
            price, size = version.get("price"), version.get("size")
        steps.append(
            {
                "event_id": version["event_id"],
                "action": version["action"],
                "ref_event_id": version.get("ref_event_id"),
                "sequence": version["sequence"],
                "decision": version["decision"],
                "price": price,
                "size": size,
                "head_before": version.get("head_before"),
                "head_after": version.get("head_after"),
            }
        )

    corrections = sum(1 for step in steps if step["action"] == "CORRECT")
    terminal = next(
        (step["event_id"] for step in steps if step["action"] in {"CANCEL", "ERROR"}), None
    )
    return {
        "trade_key": trade_key,
        "status": state["status"],
        "steps": steps,
        "version_count": len(steps),
        "correction_count": corrections,
        "final_price": state.get("price") if state["status"] == "ACTIVE" else price,
        "final_size": state.get("size") if state["status"] == "ACTIVE" else size,
        "terminal_event_id": terminal,
    }


def decision_summary(result: Mapping[str, Any]) -> DecisionSummary:
    """Roll the audit up into applied / dropped / quarantined.

    The three-way split is the useful one. A batch with hundreds of ``DROP_REPLAY``
    and zero quarantines is a healthy feed after a reconnect; a batch with one
    ``CONFLICT_EVENT_ID`` is a feed that contradicted itself and needs an owner.
    """

    payload = _result(result)
    audit = payload["audit"]

    counts: dict[str, int] = {}
    totals = {"applied": 0, "dropped": 0, "quarantined": 0}
    quarantined_rows: list[Mapping[str, Any]] = []
    for row in audit:
        decision = row["decision"]
        counts[decision] = counts.get(decision, 0) + 1
        outcome = outcome_of(decision)
        totals[outcome] += 1
        if outcome == "quarantined":
            quarantined_rows.append(row)

    return {
        "total_arrivals": len(audit),
        "applied": totals["applied"],
        "dropped": totals["dropped"],
        "quarantined": totals["quarantined"],
        "by_decision": dict(sorted(counts.items())),
        "quarantined_rows": quarantined_rows,
    }


def unresolved_report(result: Mapping[str, Any]) -> UnresolvedReport:
    """List the corrections whose target never arrived.

    ``affects_effective_trade`` is the flag to alert on: it means a trade you are
    currently publishing has a correction waiting that this batch could not apply.
    The value you hold is *known* to be superseded, and only the pending list says
    so — the trade itself looks perfectly resolved.
    """

    payload = _result(result)
    states = payload["states"]

    items: list[UnresolvedItem] = []
    stale: list[str] = []
    for entry in payload.get("pending", []):
        trade_key = entry["trade_key"]
        affects = trade_key in states and states[trade_key]["status"] == "ACTIVE"
        if affects and trade_key not in stale:
            stale.append(trade_key)
        items.append(
            {
                "event_key": entry["event_key"],
                "trade_key": trade_key,
                "action": entry["action"],
                "ref_event_id": entry["ref_event_id"],
                "affects_effective_trade": affects,
            }
        )
    return {
        "pending_count": len(items),
        "stale_trade_keys": sorted(stale),
        "items": items,
    }


def effective_trades(result: Mapping[str, Any]) -> list[EffectiveTrade]:
    """Flatten the active states into the plain rows most callers want.

    ``version_count`` travels with each row so a heavily-corrected trade is visible
    as one — a price that has been restated four times deserves a second look even
    when the final value is perfectly valid.
    """

    payload = _result(result)
    return [
        {
            "trade_key": state["trade_key"],
            "source_id": state["source_id"],
            "session_id": state["session_id"],
            "instrument_id": state["instrument_id"],
            "trade_id": state["trade_id"],
            "price": state["price"],
            "size": state["size"],
            "head_event_id": state["head_event_id"],
            "version_count": len(state["chain"]),
        }
        for state in payload.get("active", [])
    ]


__all__ = [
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
