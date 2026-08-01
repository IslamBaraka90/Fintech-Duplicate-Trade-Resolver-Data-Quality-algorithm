"""Tests for the lineage surface: chains, rollups, and what is still missing."""

from __future__ import annotations

import pytest
from conftest import EXPECTED_ACTIVE, EXPECTED_DECISIONS, events, resolve

from fintech_duplicate_resolver import (
    APPLIED_DECISIONS,
    DROPPED_DECISIONS,
    decision_summary,
    effective_trades,
    outcome_of,
    resolve_trades,
    trade_lineage,
    unresolved_report,
)

ACTIVE_KEY = EXPECTED_ACTIVE[0]


# --------------------------------------------------------------------------- #
# Decision classification
# --------------------------------------------------------------------------- #
def test_applied_and_dropped_do_not_overlap():
    assert not (APPLIED_DECISIONS & DROPPED_DECISIONS)


@pytest.mark.parametrize("decision", sorted(APPLIED_DECISIONS))
def test_applied_codes_classify_as_applied(decision: str):
    assert outcome_of(decision) == "applied"


@pytest.mark.parametrize("decision", sorted(DROPPED_DECISIONS))
def test_dropped_codes_classify_as_dropped(decision: str):
    assert outcome_of(decision) == "dropped"


@pytest.mark.parametrize(
    "decision",
    ["CONFLICT_EVENT_ID", "CONFLICT_SEQUENCE", "REJECT_INVALID", "REJECT_TERMINAL",
     "REJECT_STALE_REFERENCE", "REJECT_CROSS_KEY_REFERENCE", "PENDING_REFERENCE"],
)
def test_everything_else_is_quarantined(decision: str):
    assert outcome_of(decision) == "quarantined"


def test_every_decision_the_resolver_emits_is_classified():
    for decision in set(EXPECTED_DECISIONS):
        assert outcome_of(decision) in {"applied", "dropped", "quarantined"}


def test_dropped_and_quarantined_are_never_conflated():
    """A dropped replay is a healthy feed; a conflict is a feed contradicting itself."""

    assert outcome_of("DROP_REPLAY") != outcome_of("CONFLICT_EVENT_ID")


# --------------------------------------------------------------------------- #
# Trade lineage
# --------------------------------------------------------------------------- #
def test_the_lineage_reconstructs_the_applied_chain():
    lineage = trade_lineage(resolve(), ACTIVE_KEY)
    assert [step["action"] for step in lineage["steps"]] == ["NEW", "CORRECT"]
    assert lineage["version_count"] == 2
    assert lineage["correction_count"] == 1
    assert lineage["status"] == "ACTIVE"


def test_the_lineage_carries_the_values_in_force_after_each_step():
    steps = trade_lineage(resolve(), ACTIVE_KEY)["steps"]
    assert (steps[0]["price"], steps[0]["size"]) == (80.0, 30)
    assert (steps[1]["price"], steps[1]["size"]) == (80.5, 32)


def test_the_final_values_match_the_effective_state():
    result = resolve()
    lineage = trade_lineage(result, ACTIVE_KEY)
    state = result["states"][ACTIVE_KEY]
    assert lineage["final_price"] == state["price"]
    assert lineage["final_size"] == state["size"]


def test_the_lineage_records_the_head_transition_of_each_step():
    steps = trade_lineage(resolve(), ACTIVE_KEY)["steps"]
    assert steps[0]["head_before"] is None
    assert steps[0]["head_after"] == steps[0]["event_id"]
    assert steps[1]["head_before"] == steps[0]["event_id"]


def test_a_terminated_trade_reports_its_tombstone_event():
    result = resolve()
    terminal_key = result["tombstones"][0]["trade_key"]
    lineage = trade_lineage(result, terminal_key)
    assert lineage["status"] in {"CANCELED", "ERRORED"}
    assert lineage["terminal_event_id"] is not None
    assert lineage["steps"][-1]["action"] in {"CANCEL", "ERROR"}


def test_rejected_messages_never_enter_the_lineage():
    """A rejected correction is in the audit; it was never part of the history."""

    result = resolve()
    lineage = trade_lineage(result, ACTIVE_KEY)
    for step in lineage["steps"]:
        assert outcome_of(step["decision"]) == "applied"


def test_an_unknown_trade_key_raises():
    with pytest.raises(KeyError):
        trade_lineage(resolve(), "NO|SUCH|TRADE|KEY")


def test_the_lineage_rejects_a_non_result():
    with pytest.raises(TypeError):
        trade_lineage({"active": []}, ACTIVE_KEY)


# --------------------------------------------------------------------------- #
# Decision summary
# --------------------------------------------------------------------------- #
def test_the_summary_splits_the_batch_three_ways():
    summary = decision_summary(resolve())
    assert summary["total_arrivals"] == 24
    assert summary["applied"] == 11
    assert summary["dropped"] == 2
    assert summary["quarantined"] == 11
    assert summary["applied"] + summary["dropped"] + summary["quarantined"] == 24


def test_the_summary_counts_every_decision_code():
    summary = decision_summary(resolve())
    assert sum(summary["by_decision"].values()) == summary["total_arrivals"]
    assert summary["by_decision"]["APPLY_NEW"] == 5


def test_the_summary_returns_the_quarantined_rows_with_reasons():
    summary = decision_summary(resolve())
    assert len(summary["quarantined_rows"]) == summary["quarantined"]
    for row in summary["quarantined_rows"]:
        assert row["reason"]
        assert outcome_of(row["decision"]) == "quarantined"


def test_a_healthy_replay_batch_is_all_applied_and_dropped():
    first = next(e for e in events() if e["action"] == "NEW")
    summary = decision_summary(resolve_trades([first, dict(first)]))
    assert summary["quarantined"] == 0
    assert summary["applied"] == 1
    assert summary["dropped"] == 1


def test_an_empty_batch_summarizes_to_zero():
    summary = decision_summary(resolve_trades([]))
    assert summary["total_arrivals"] == 0
    assert summary["by_decision"] == {}


# --------------------------------------------------------------------------- #
# Unresolved report — the operationally critical one
# --------------------------------------------------------------------------- #
def test_the_report_lists_the_pending_reference():
    report = unresolved_report(resolve())
    assert report["pending_count"] == 1
    assert report["items"][0]["ref_event_id"] == "MISSING"
    assert report["items"][0]["action"] == "CORRECT"


def test_a_pending_correction_on_a_terminated_trade_does_not_affect_it():
    """The fixture's pending target is a trade that never became effective."""

    report = unresolved_report(resolve())
    assert report["items"][0]["affects_effective_trade"] is False
    assert report["stale_trade_keys"] == []


def test_a_pending_correction_on_an_active_trade_marks_it_stale():
    """The alert condition: a published trade with an unappliable correction."""

    rows = events()
    active_new = next(
        e for e in rows
        if e["action"] == "NEW" and e["trade_id"] == ACTIVE_KEY.split("|")[-1]
    )
    rows.append({
        **{k: v for k, v in active_new.items() if k not in {"price", "size"}},
        "event_id": "ORPHAN",
        "action": "CORRECT",
        "ref_event_id": "NEVER-ARRIVED",
        "sequence": 900,
        "price": 99.0,
        "size": 1,
    })
    report = unresolved_report(resolve_trades(rows))
    assert report["pending_count"] >= 1
    assert ACTIVE_KEY in report["stale_trade_keys"]
    orphan = next(i for i in report["items"] if i["ref_event_id"] == "NEVER-ARRIVED")
    assert orphan["affects_effective_trade"] is True


def test_a_clean_batch_has_nothing_unresolved():
    first = next(e for e in events() if e["action"] == "NEW")
    report = unresolved_report(resolve_trades([first]))
    assert report["pending_count"] == 0
    assert report["stale_trade_keys"] == []


# --------------------------------------------------------------------------- #
# Effective trades
# --------------------------------------------------------------------------- #
def test_effective_trades_flattens_the_active_states():
    trades = effective_trades(resolve())
    assert [t["trade_key"] for t in trades] == EXPECTED_ACTIVE
    assert trades[0]["price"] == 80.5
    assert trades[0]["size"] == 32


def test_version_count_reveals_a_corrected_trade():
    """A price restated several times deserves a second look."""

    trade = effective_trades(resolve())[0]
    assert trade["version_count"] == 2       # NEW + one CORRECT
    assert trade["head_event_id"] == "E13"


def test_a_never_corrected_trade_has_one_version():
    first = next(e for e in events() if e["action"] == "NEW")
    trade = effective_trades(resolve_trades([first]))[0]
    assert trade["version_count"] == 1


def test_terminated_trades_are_absent():
    result = resolve()
    keys = {t["trade_key"] for t in effective_trades(result)}
    for state in result["tombstones"]:
        assert state["trade_key"] not in keys


def test_effective_trades_of_an_empty_batch_is_empty():
    assert effective_trades(resolve_trades([])) == []
