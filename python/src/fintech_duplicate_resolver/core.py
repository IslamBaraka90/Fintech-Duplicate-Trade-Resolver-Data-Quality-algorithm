"""Reference duplicate-trade lifecycle resolver.

A trade feed does not deliver trades. It delivers *messages about* trades, and the
same trade can arrive many times: replayed after a reconnect, corrected an hour
later, cancelled, or busted. Turning that stream into "what actually traded"
requires deciding which arrivals are the same event and which supersede which — and
almost every wrong answer is silent.

The resolver separates two ideas that look alike and are not:

``event_id``
    identifies one **message**. Two arrivals with the same scoped ``event_id`` are
    the same message replayed — a duplicate to drop.
``trade_id``
    identifies one **trade**. A ``NEW`` followed by a ``CORRECT`` carries two
    distinct ``event_id``s and one ``trade_id``: not a duplicate, a lifecycle.

Both are scoped by ``source_id`` and ``session_id``, because the same identifier
from two venues is two different things.

Four properties are worth knowing before using it.

**A replay is proved, not assumed.** Two messages sharing an ``event_id`` are only
treated as one if their normalized payloads are byte-identical. If they differ, the
resolver does not pick a winner — it quarantines **every** variant as
``CONFLICT_EVENT_ID``, because the feed has contradicted itself and guessing would
be inventing a trade.

**Arrival order is not source order.** Messages are replayed in ``sequence`` order,
not the order they showed up, so a correction that arrives before its ``NEW`` still
applies correctly. Two events claiming the same source sequence are
``CONFLICT_SEQUENCE``: the ordering is genuinely ambiguous.

**A reference must be to the *current* version.** A ``CORRECT`` that points at a
superseded version is ``REJECT_STALE_REFERENCE`` rather than being applied anyway,
and one pointing at a different trade key is ``REJECT_CROSS_KEY_REFERENCE``. A
reference that has not arrived is ``PENDING_REFERENCE`` — held, not dropped, because
the message may simply be late.

**Terminal is terminal.** ``CANCEL`` and ``ERROR`` create a tombstone, and this
package's policy does not reinstate a cancelled trade. That is a *policy*, stated in
``POLICY_VERSION``, not a law of markets — a feed adapter whose venue permits
reinstatement must say so explicitly rather than inherit this one silently.

The resolver never edits input messages.  It materializes an effective trade
view from a feed-adapter contract while retaining every arrival and decision.

Companion article (canonical): https://thefintechbuilder.com/market-data-engineering/cleaning-and-validation/duplicate-trade-resolver/
Catalog topic id: D01-F02-A05  (Domain D01 — Market Data Engineering / Family D01-F02 — Cleaning and Validation)
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import json
from math import isfinite
from typing import Any, Iterable, Mapping

POLICY_VERSION = "synthetic-lifecycle-v2"
ACTIONS = {"NEW", "CORRECT", "CANCEL", "ERROR"}
REQUIRED_TEXT = ("source_id", "session_id", "instrument_id", "event_id", "trade_id", "action", "receive_ts")


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("receive_ts must include a UTC offset")
    return parsed


def _normalize(raw: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    event = dict(raw)
    errors: list[str] = []
    for field in REQUIRED_TEXT:
        if not isinstance(event.get(field), str) or not event[field].strip():
            errors.append(f"{field} must be a non-empty string")
    action = str(event.get("action", "")).upper()
    event["action"] = action
    if action not in ACTIONS:
        errors.append("action must be NEW, CORRECT, CANCEL, or ERROR")
    # Strictly an integer, never a coerced float or numeric string: `int(1.5)`
    # truncates to 1 in Python while TypeScript's `Number.isInteger` rejects it,
    # and a silently truncated sequence reorders the whole replay.
    sequence = event.get("sequence")
    if isinstance(sequence, bool) or not isinstance(sequence, int):
        errors.append("sequence must be an integer")
    elif sequence < 0:
        errors.append("sequence must be non-negative")
    try:
        event["_receive_sort"] = _parse_timestamp(str(event.get("receive_ts", ""))).timestamp()
    except ValueError:
        errors.append("receive_ts must be a valid timezone-bearing ISO timestamp")

    ref = event.get("ref_event_id")
    if action == "NEW" and ref not in (None, ""):
        errors.append("NEW must not carry ref_event_id")
    if action in {"CORRECT", "CANCEL", "ERROR"} and (not isinstance(ref, str) or not ref.strip()):
        errors.append(f"{action} requires ref_event_id")

    if action in {"NEW", "CORRECT"}:
        try:
            price = float(event["price"])
            size = int(event["size"])
            if not isfinite(price) or price <= 0:
                errors.append("price must be finite and positive")
            if size <= 0:
                errors.append("size must be a positive integer number of shares")
            event["price"], event["size"] = price, size
        except (KeyError, TypeError, ValueError, OverflowError):
            errors.append(f"{action} requires finite positive price and integer size")
    elif "price" in event or "size" in event:
        errors.append(f"{action} must not replace price or size")
    return event, errors


def _event_key(event: Mapping[str, Any]) -> str:
    return "|".join(str(event[name]) for name in ("source_id", "session_id", "event_id"))


def _trade_key(event: Mapping[str, Any]) -> str:
    return "|".join(str(event[name]) for name in ("source_id", "session_id", "instrument_id", "trade_id"))


def _public(event: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in event.items() if not key.startswith("_")}


def _fingerprint(event: Mapping[str, Any]) -> str:
    return json.dumps(_public(event), sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def resolve_trades(events: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Resolve one batch using source sequence while preserving arrival order.

    Identifiers and terminal precedence are package choices.  A production feed
    adapter must map its own fields and lifecycle rules into this contract.
    """

    rows = [dict(item) for item in events]
    audit_by_index: dict[int, dict[str, Any]] = {}
    raw_history: list[dict[str, Any]] = []
    valid: list[tuple[int, dict[str, Any]]] = []

    for index, raw in enumerate(rows):
        normalized, errors = _normalize(raw)
        raw_history.append({"arrival_index": index, "event": dict(raw), "validation_errors": errors})
        if errors:
            audit_by_index[index] = {
                "arrival_index": index,
                "event_id": raw.get("event_id"),
                "trade_id": raw.get("trade_id"),
                "decision": "REJECT_INVALID",
                "reason": "; ".join(errors),
            }
        else:
            valid.append((index, normalized))

    grouped: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for index, event in valid:
        grouped[_event_key(event)].append((index, event))

    canonical: list[tuple[int, dict[str, Any]]] = []
    representative: dict[str, int] = {}
    for key, group in grouped.items():
        fingerprints = {_fingerprint(event) for _, event in group}
        if len(fingerprints) > 1:
            for index, event in group:
                audit_by_index[index] = {
                    "arrival_index": index,
                    "event_id": event["event_id"],
                    "trade_id": event["trade_id"],
                    "decision": "CONFLICT_EVENT_ID",
                    "reason": "same scoped event_id arrived with different payloads; all variants quarantined",
                }
            continue
        first_index, first_event = min(group, key=lambda pair: pair[0])
        canonical.append((first_index, first_event))
        representative[key] = first_index
        for index, event in group:
            if index != first_index:
                audit_by_index[index] = {
                    "arrival_index": index,
                    "event_id": event["event_id"],
                    "trade_id": event["trade_id"],
                    "decision": "DROP_REPLAY",
                    "reason": "byte-equivalent normalized event_id already retained",
                }

    sequence_groups: dict[tuple[str, str, int], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for item in canonical:
        event = item[1]
        sequence_groups[(event["source_id"], event["session_id"], event["sequence"])].append(item)

    eligible: list[tuple[int, dict[str, Any]]] = []
    for group in sequence_groups.values():
        if len(group) > 1:
            for index, event in group:
                audit_by_index[index] = {
                    "arrival_index": index,
                    "event_id": event["event_id"],
                    "trade_id": event["trade_id"],
                    "decision": "CONFLICT_SEQUENCE",
                    "reason": "two event IDs share one source/session sequence; ordering is ambiguous",
                }
        else:
            eligible.extend(group)

    eligible.sort(key=lambda pair: (
        pair[1]["source_id"], pair[1]["session_id"], pair[1]["sequence"],
        pair[1]["_receive_sort"], pair[1]["event_id"],
    ))

    eligible_by_key = {_event_key(event): event for _, event in eligible}
    event_trade_keys: dict[str, str] = {}
    states: dict[str, dict[str, Any]] = {}
    versions: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []

    def record(index: int, event: dict[str, Any], decision: str, reason: str, before: str | None, after: str | None) -> None:
        audit_by_index[index] = {
            "arrival_index": index,
            "event_id": event["event_id"],
            "trade_id": event["trade_id"],
            "decision": decision,
            "reason": reason,
        }
        versions.append({
            "event_key": _event_key(event), "trade_key": _trade_key(event),
            "event_id": event["event_id"], "action": event["action"],
            "ref_event_id": event.get("ref_event_id"), "sequence": event["sequence"],
            "price": event.get("price"), "size": event.get("size"),
            "decision": decision, "head_before": before, "head_after": after,
        })

    for index, event in eligible:
        event_key, trade_key, action = _event_key(event), _trade_key(event), event["action"]
        event_trade_keys[event_key] = trade_key
        current = states.get(trade_key)
        before = current["head_event_id"] if current else None

        if action == "NEW":
            if current is not None:
                record(index, event, "DROP_DUPLICATE_KEY", "trade key already has an active or terminal chain", before, before)
                continue
            states[trade_key] = {
                "trade_key": trade_key, "source_id": event["source_id"], "session_id": event["session_id"],
                "instrument_id": event["instrument_id"], "trade_id": event["trade_id"],
                "status": "ACTIVE", "head_event_id": event["event_id"], "head_event_key": event_key,
                "price": event["price"], "size": event["size"], "chain": [event["event_id"]],
            }
            record(index, event, "APPLY_NEW", "first valid NEW for this scoped trade key", None, event["event_id"])
            continue

        ref_key = "|".join((event["source_id"], event["session_id"], event["ref_event_id"]))
        if ref_key not in eligible_by_key or ref_key not in event_trade_keys:
            decision = "PENDING_REFERENCE"
            reason = "referenced event is missing, quarantined, or not yet valid in source sequence"
            pending.append({"event_key": event_key, "trade_key": trade_key, "ref_event_id": event["ref_event_id"], "action": action})
            record(index, event, decision, reason, before, before)
            continue
        if event_trade_keys[ref_key] != trade_key:
            record(index, event, "REJECT_CROSS_KEY_REFERENCE", "reference crosses instrument, trade, source, or session boundary", before, before)
            continue
        if current is None:
            pending.append({"event_key": event_key, "trade_key": trade_key, "ref_event_id": event["ref_event_id"], "action": action})
            record(index, event, "PENDING_REFERENCE", "referenced event did not produce an effective trade", None, None)
            continue
        if current["status"] != "ACTIVE":
            record(index, event, "REJECT_TERMINAL", "package policy does not reinstate canceled or erroneous trades", before, before)
            continue
        if current["head_event_key"] != ref_key:
            record(index, event, "REJECT_STALE_REFERENCE", "reference is not the current applied version", before, before)
            continue

        current = dict(current)
        current["head_event_id"], current["head_event_key"] = event["event_id"], event_key
        current["chain"] = [*current["chain"], event["event_id"]]
        if action == "CORRECT":
            current["price"], current["size"] = event["price"], event["size"]
            states[trade_key] = current
            record(index, event, "APPLY_CORRECTION", "correction references the current active version", before, event["event_id"])
        else:
            current["status"] = "CANCELED" if action == "CANCEL" else "ERRORED"
            current["tombstone"] = {"action": action, "event_id": event["event_id"], "ref_event_id": event["ref_event_id"]}
            states[trade_key] = current
            decision = "APPLY_CANCEL" if action == "CANCEL" else "APPLY_ERROR"
            record(index, event, decision, f"{action} creates a terminal tombstone under package policy", before, event["event_id"])

    active = [dict(state) for _, state in sorted(states.items()) if state["status"] == "ACTIVE"]
    tombstones = [dict(state) for _, state in sorted(states.items()) if state["status"] != "ACTIVE"]
    return {
        "policy_version": POLICY_VERSION,
        "active": active,
        "states": {key: dict(value) for key, value in sorted(states.items())},
        "tombstones": tombstones,
        "pending": pending,
        "versions": versions,
        "raw_history": raw_history,
        "audit": [audit_by_index[index] for index in range(len(rows))],
    }
