"""Contract tests for the duplicate-trade lifecycle resolver.

The shared fixture's 24 arrivals are the cross-language acceptance anchor. Arrival
order is deliberately different from source sequence, and every one of the thirteen
decision codes is exercised.
"""

from __future__ import annotations

import copy

import pytest
from conftest import (
    EVENTS,
    EXPECTED_ACTIVE,
    EXPECTED_DECISIONS,
    EXPECTED_TOMBSTONES,
    events,
    resolve,
)

from fintech_duplicate_resolver import POLICY_VERSION, resolve_trades


def decisions(result: dict) -> list[str]:
    return [row["decision"] for row in result["audit"]]


# --------------------------------------------------------------------------- #
# The shared fixture
# --------------------------------------------------------------------------- #
def test_every_arrival_gets_the_expected_decision():
    assert decisions(resolve()) == EXPECTED_DECISIONS


def test_the_active_trade_keys_match():
    assert [state["trade_key"] for state in resolve()["active"]] == EXPECTED_ACTIVE


def test_the_tombstone_statuses_match():
    assert [state["status"] for state in resolve()["tombstones"]] == EXPECTED_TOMBSTONES


def test_one_audit_row_per_arrival_in_arrival_order():
    result = resolve()
    assert len(result["audit"]) == len(EVENTS)
    assert [row["arrival_index"] for row in result["audit"]] == list(range(len(EVENTS)))


def test_the_fixture_exercises_every_decision_code():
    """Thirteen distinct outcomes, so no branch is untested."""

    assert len(set(EXPECTED_DECISIONS)) == 13


def test_raw_history_retains_every_arrival_untouched():
    result = resolve()
    assert len(result["raw_history"]) == len(EVENTS)
    for entry, original in zip(result["raw_history"], EVENTS):
        assert entry["event"] == original


def test_the_policy_version_is_stated():
    assert resolve()["policy_version"] == POLICY_VERSION == "synthetic-lifecycle-v2"


def test_an_empty_batch_resolves_to_nothing():
    result = resolve_trades([])
    assert result["active"] == []
    assert result["audit"] == []
    assert result["pending"] == []


# --------------------------------------------------------------------------- #
# Message identity vs trade identity
# --------------------------------------------------------------------------- #
def test_a_byte_identical_replay_is_dropped():
    """Same scoped event_id, same payload: one message, seen twice."""

    first = next(e for e in events() if e["action"] == "NEW")
    result = resolve_trades([first, copy.deepcopy(first)])
    assert decisions(result) == ["APPLY_NEW", "DROP_REPLAY"]
    assert len(result["active"]) == 1


def test_a_differing_replay_quarantines_every_variant():
    """The feed contradicted itself; picking a winner would invent a trade."""

    first = next(e for e in events() if e["action"] == "NEW")
    conflicting = {**copy.deepcopy(first), "price": first["price"] + 1}
    result = resolve_trades([first, conflicting])
    assert decisions(result) == ["CONFLICT_EVENT_ID", "CONFLICT_EVENT_ID"]
    assert result["active"] == []          # neither variant is trusted


def test_a_correction_is_a_lifecycle_not_a_duplicate():
    """Two event_ids, one trade_id — the distinction the algorithm turns on."""

    result = resolve()
    lineage = result["states"][EXPECTED_ACTIVE[0]]
    assert len(lineage["chain"]) == 2
    assert lineage["status"] == "ACTIVE"
    assert lineage["chain"][0] != lineage["chain"][1]


def test_identity_is_scoped_by_source_and_session():
    """The same event_id from two venues is two different messages."""

    first = next(e for e in events() if e["action"] == "NEW")
    other_source = {**copy.deepcopy(first), "source_id": "SIP-Y"}
    result = resolve_trades([first, other_source])
    assert decisions(result) == ["APPLY_NEW", "APPLY_NEW"]
    assert len(result["active"]) == 2


def test_a_second_new_for_one_trade_key_is_dropped():
    first = next(e for e in events() if e["action"] == "NEW")
    twin = {**copy.deepcopy(first), "event_id": "OTHER", "sequence": first["sequence"] + 100}
    result = resolve_trades([first, twin])
    assert decisions(result) == ["APPLY_NEW", "DROP_DUPLICATE_KEY"]


# --------------------------------------------------------------------------- #
# Ordering
# --------------------------------------------------------------------------- #
def test_arrival_order_differs_from_source_order_in_the_fixture():
    sequences = [event["sequence"] for event in EVENTS]
    assert sequences != sorted(sequences)


def test_reordering_the_arrivals_does_not_change_the_outcome():
    """Replay is by source sequence, so arrival order must not matter."""

    baseline = resolve()
    shuffled = resolve(list(reversed(events())))
    assert [s["trade_key"] for s in shuffled["active"]] == [s["trade_key"] for s in baseline["active"]]
    assert shuffled["states"] == baseline["states"]


def test_two_events_sharing_a_source_sequence_are_ambiguous():
    rows = events()[:2]
    rows[1] = {**rows[1], "sequence": rows[0]["sequence"]}
    result = resolve_trades(rows)
    assert "CONFLICT_SEQUENCE" in decisions(result)


# --------------------------------------------------------------------------- #
# References
# --------------------------------------------------------------------------- #
def test_a_reference_to_a_missing_event_is_held_not_dropped():
    result = resolve()
    pending = result["pending"]
    assert len(pending) == 1
    assert pending[0]["ref_event_id"] == "MISSING"
    assert "PENDING_REFERENCE" in decisions(result)


def test_a_stale_reference_is_rejected():
    """Pointing at a superseded version is not the same as pointing at the head."""

    assert "REJECT_STALE_REFERENCE" in EXPECTED_DECISIONS


def test_a_cross_key_reference_is_rejected():
    assert "REJECT_CROSS_KEY_REFERENCE" in EXPECTED_DECISIONS


def test_a_new_may_not_carry_a_reference():
    first = next(e for e in events() if e["action"] == "NEW")
    result = resolve_trades([{**first, "ref_event_id": "SOMETHING"}])
    assert decisions(result) == ["REJECT_INVALID"]


@pytest.mark.parametrize("action", ["CORRECT", "CANCEL", "ERROR"])
def test_a_non_new_action_requires_a_reference(action: str):
    first = next(e for e in events() if e["action"] == "NEW")
    row = {k: v for k, v in first.items() if k not in {"price", "size"}}
    row.update({"event_id": "X", "action": action, "sequence": 999})
    result = resolve_trades([row])
    assert decisions(result) == ["REJECT_INVALID"]


# --------------------------------------------------------------------------- #
# Terminal is terminal — a stated policy
# --------------------------------------------------------------------------- #
def test_a_terminal_trade_is_not_reinstated():
    assert "REJECT_TERMINAL" in EXPECTED_DECISIONS
    for state in resolve()["tombstones"]:
        assert state["status"] in {"CANCELED", "ERRORED"}
        assert "tombstone" in state


def test_a_tombstone_records_what_ended_the_trade():
    tombstone = resolve()["tombstones"][0]
    assert tombstone["tombstone"]["action"] in {"CANCEL", "ERROR"}
    assert tombstone["tombstone"]["event_id"]
    assert tombstone["tombstone"]["ref_event_id"]


def test_cancelled_trades_are_absent_from_active():
    result = resolve()
    active_keys = {state["trade_key"] for state in result["active"]}
    tombstone_keys = {state["trade_key"] for state in result["tombstones"]}
    assert not (active_keys & tombstone_keys)


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "field", ["source_id", "session_id", "instrument_id", "event_id", "trade_id", "receive_ts"]
)
def test_a_missing_identity_field_is_rejected_not_raised(field: str):
    """A bad row must not abort the batch."""

    rows = events()
    rows[0] = {**rows[0], field: ""}
    result = resolve_trades(rows)
    assert result["audit"][0]["decision"] == "REJECT_INVALID"
    assert len(result["audit"]) == len(rows)     # the rest still resolved


@pytest.mark.parametrize("action", ["", "BUY", "new ", None])
def test_an_unknown_action_is_rejected(action):
    rows = events()
    rows[0] = {**rows[0], "action": action}
    assert resolve_trades(rows)["audit"][0]["decision"] == "REJECT_INVALID"


def test_a_lowercase_action_is_normalized():
    rows = [{**next(e for e in events() if e["action"] == "NEW"), "action": "new"}]
    assert resolve_trades(rows)["audit"][0]["decision"] == "APPLY_NEW"


@pytest.mark.parametrize(
    "sequence", ["", -1, "abc", None, 1.5, "5", True],
    ids=["empty", "negative", "text", "none", "fractional", "numeric-string", "bool"],
)
def test_a_bad_sequence_is_rejected(sequence):
    """A sequence must be a real integer, not something that coerces to one.

    `int(1.5)` truncates to 1 in Python while TypeScript's `Number.isInteger`
    rejects it — and a silently truncated sequence reorders the entire replay, which
    is the one thing this resolver exists to get right. Both now refuse it.
    """

    rows = events()
    rows[0] = {**rows[0], "sequence": sequence}
    assert resolve_trades(rows)["audit"][0]["decision"] == "REJECT_INVALID"


@pytest.mark.parametrize("price", [0, -1, "abc", None, float("inf")])
def test_a_bad_price_is_rejected(price):
    rows = events()
    first = next(i for i, e in enumerate(rows) if e["action"] == "NEW")
    rows[first] = {**rows[first], "price": price}
    assert resolve_trades(rows)["audit"][first]["decision"] == "REJECT_INVALID"


@pytest.mark.parametrize("size", [0, -5, "abc", None])
def test_a_bad_size_is_rejected(size):
    rows = events()
    first = next(i for i, e in enumerate(rows) if e["action"] == "NEW")
    rows[first] = {**rows[first], "size": size}
    assert resolve_trades(rows)["audit"][first]["decision"] == "REJECT_INVALID"


def test_a_terminal_action_may_not_replace_price_or_size():
    rows = events()
    index = next(i for i, e in enumerate(rows) if e["action"] == "CANCEL")
    rows[index] = {**rows[index], "price": 1.0}
    assert resolve_trades(rows)["audit"][index]["decision"] == "REJECT_INVALID"


@pytest.mark.parametrize("value", ["2026-07-20", "not-a-time", ""])
def test_a_timestamp_without_an_offset_is_rejected(value: str):
    rows = events()
    rows[0] = {**rows[0], "receive_ts": value}
    assert resolve_trades(rows)["audit"][0]["decision"] == "REJECT_INVALID"


def test_every_rejection_carries_a_reason():
    rows = events()
    rows[0] = {**rows[0], "event_id": ""}
    row = resolve_trades(rows)["audit"][0]
    assert row["decision"] == "REJECT_INVALID"
    assert row["reason"]


def test_input_events_are_never_mutated():
    rows = events()
    before = copy.deepcopy(rows)
    resolve_trades(rows)
    assert rows == before


def test_every_audit_row_carries_a_reason():
    for row in resolve()["audit"]:
        assert row["reason"], row["decision"]
