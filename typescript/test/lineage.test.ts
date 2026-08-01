/** Tests for the lineage surface: chains, rollups, and what is still missing. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { resolveTrades, type TradeEvent } from "../src/duplicateResolver.ts";
import {
  APPLIED_DECISIONS,
  DROPPED_DECISIONS,
  decisionSummary,
  effectiveTrades,
  outcomeOf,
  tradeLineage,
  unresolvedReport,
  type ResolutionResult,
} from "../src/lineage.ts";
import { EXPECTED_ACTIVE, EXPECTED_DECISIONS, events, resolve } from "./fixtures.ts";

const ACTIVE_KEY = EXPECTED_ACTIVE[0]!;
const run = (rows: TradeEvent[]) => resolveTrades(rows) as unknown as ResolutionResult;
const firstNew = () => events().find((e) => e.action === "NEW")!;

// --- decision classification ------------------------------------------------- //
test("applied and dropped do not overlap", () => {
  for (const decision of APPLIED_DECISIONS) assert.ok(!DROPPED_DECISIONS.has(decision));
});

for (const decision of [...APPLIED_DECISIONS].sort()) {
  test(`applied code classifies as applied (${decision})`, () => {
    assert.equal(outcomeOf(decision), "applied");
  });
}

for (const decision of [...DROPPED_DECISIONS].sort()) {
  test(`dropped code classifies as dropped (${decision})`, () => {
    assert.equal(outcomeOf(decision), "dropped");
  });
}

for (const decision of [
  "CONFLICT_EVENT_ID", "CONFLICT_SEQUENCE", "REJECT_INVALID", "REJECT_TERMINAL",
  "REJECT_STALE_REFERENCE", "REJECT_CROSS_KEY_REFERENCE", "PENDING_REFERENCE",
]) {
  test(`everything else is quarantined (${decision})`, () => {
    assert.equal(outcomeOf(decision), "quarantined");
  });
}

test("every decision the resolver emits is classified", () => {
  for (const decision of new Set(EXPECTED_DECISIONS)) {
    assert.ok(["applied", "dropped", "quarantined"].includes(outcomeOf(decision)));
  }
});

test("dropped and quarantined are never conflated", () => {
  assert.notEqual(outcomeOf("DROP_REPLAY"), outcomeOf("CONFLICT_EVENT_ID"));
});

// --- trade lineage ----------------------------------------------------------- //
test("the lineage reconstructs the applied chain", () => {
  const lineage = tradeLineage(resolve(), ACTIVE_KEY);
  assert.deepEqual(lineage.steps.map((s) => s.action), ["NEW", "CORRECT"]);
  assert.equal(lineage.version_count, 2);
  assert.equal(lineage.correction_count, 1);
  assert.equal(lineage.status, "ACTIVE");
});

test("the lineage carries the values in force after each step", () => {
  const steps = tradeLineage(resolve(), ACTIVE_KEY).steps;
  assert.equal(steps[0]!.price, 80);
  assert.equal(steps[0]!.size, 30);
  assert.equal(steps[1]!.price, 80.5);
  assert.equal(steps[1]!.size, 32);
});

test("the final values match the effective state", () => {
  const result = resolve();
  const lineage = tradeLineage(result, ACTIVE_KEY);
  const state = result.states[ACTIVE_KEY]!;
  assert.equal(lineage.final_price, state.price);
  assert.equal(lineage.final_size, state.size);
});

test("the lineage records the head transition of each step", () => {
  const steps = tradeLineage(resolve(), ACTIVE_KEY).steps;
  assert.equal(steps[0]!.head_before, null);
  assert.equal(steps[0]!.head_after, steps[0]!.event_id);
  assert.equal(steps[1]!.head_before, steps[0]!.event_id);
});

test("a terminated trade reports its tombstone event", () => {
  const result = resolve();
  const tombstones = result.tombstones as Array<Record<string, unknown>>;
  const lineage = tradeLineage(result, tombstones[0]!.trade_key as string);
  assert.ok(["CANCELED", "ERRORED"].includes(lineage.status));
  assert.notEqual(lineage.terminal_event_id, null);
  assert.ok(["CANCEL", "ERROR"].includes(lineage.steps.at(-1)!.action));
});

test("rejected messages never enter the lineage", () => {
  for (const step of tradeLineage(resolve(), ACTIVE_KEY).steps) {
    assert.equal(outcomeOf(step.decision), "applied");
  }
});

test("an unknown trade key throws", () => {
  assert.throws(() => tradeLineage(resolve(), "NO|SUCH|TRADE|KEY"));
});

test("the lineage rejects a non-result", () => {
  assert.throws(
    () => tradeLineage({ active: [] } as unknown as ResolutionResult, ACTIVE_KEY),
    TypeError,
  );
});

// --- decision summary --------------------------------------------------------- //
test("the summary splits the batch three ways", () => {
  const summary = decisionSummary(resolve());
  assert.equal(summary.total_arrivals, 24);
  assert.equal(summary.applied, 11);
  assert.equal(summary.dropped, 2);
  assert.equal(summary.quarantined, 11);
  assert.equal(summary.applied + summary.dropped + summary.quarantined, 24);
});

test("the summary counts every decision code", () => {
  const summary = decisionSummary(resolve());
  const total = Object.values(summary.by_decision).reduce((a, b) => a + b, 0);
  assert.equal(total, summary.total_arrivals);
  assert.equal(summary.by_decision.APPLY_NEW, 5);
});

test("the summary returns the quarantined rows with reasons", () => {
  const summary = decisionSummary(resolve());
  assert.equal(summary.quarantined_rows.length, summary.quarantined);
  for (const row of summary.quarantined_rows) {
    assert.ok(row.reason);
    assert.equal(outcomeOf(row.decision as string), "quarantined");
  }
});

test("a healthy replay batch is all applied and dropped", () => {
  const first = firstNew();
  const summary = decisionSummary(run([first, structuredClone(first)]));
  assert.equal(summary.quarantined, 0);
  assert.equal(summary.applied, 1);
  assert.equal(summary.dropped, 1);
});

test("an empty batch summarizes to zero", () => {
  const summary = decisionSummary(run([]));
  assert.equal(summary.total_arrivals, 0);
  assert.deepEqual(summary.by_decision, {});
});

// --- unresolved report --------------------------------------------------------- //
test("the report lists the pending reference", () => {
  const report = unresolvedReport(resolve());
  assert.equal(report.pending_count, 1);
  assert.equal(report.items[0]!.ref_event_id, "MISSING");
  assert.equal(report.items[0]!.action, "CORRECT");
});

test("a pending correction on a terminated trade does not affect it", () => {
  const report = unresolvedReport(resolve());
  assert.equal(report.items[0]!.affects_effective_trade, false);
  assert.deepEqual(report.stale_trade_keys, []);
});

test("a pending correction on an active trade marks it stale", () => {
  const rows = events();
  const tradeId = ACTIVE_KEY.split("|").at(-1)!;
  const activeNew = rows.find((e) => e.action === "NEW" && e.trade_id === tradeId)!;
  const orphan = { ...structuredClone(activeNew) } as Record<string, unknown>;
  Object.assign(orphan, {
    event_id: "ORPHAN",
    action: "CORRECT",
    ref_event_id: "NEVER-ARRIVED",
    sequence: 900,
    price: 99,
    size: 1,
  });
  rows.push(orphan as TradeEvent);

  const report = unresolvedReport(run(rows));
  assert.ok(report.pending_count >= 1);
  assert.ok(report.stale_trade_keys.includes(ACTIVE_KEY));
  const item = report.items.find((i) => i.ref_event_id === "NEVER-ARRIVED")!;
  assert.equal(item.affects_effective_trade, true);
});

test("a clean batch has nothing unresolved", () => {
  const report = unresolvedReport(run([firstNew()]));
  assert.equal(report.pending_count, 0);
  assert.deepEqual(report.stale_trade_keys, []);
});

// --- effective trades ----------------------------------------------------------- //
test("effective trades flattens the active states", () => {
  const trades = effectiveTrades(resolve());
  assert.deepEqual(trades.map((t) => t.trade_key), EXPECTED_ACTIVE);
  assert.equal(trades[0]!.price, 80.5);
  assert.equal(trades[0]!.size, 32);
});

test("version count reveals a corrected trade", () => {
  const trade = effectiveTrades(resolve())[0]!;
  assert.equal(trade.version_count, 2);
  assert.equal(trade.head_event_id, "E13");
});

test("a never-corrected trade has one version", () => {
  assert.equal(effectiveTrades(run([firstNew()]))[0]!.version_count, 1);
});

test("terminated trades are absent", () => {
  const result = resolve();
  const keys = new Set(effectiveTrades(result).map((t) => t.trade_key));
  const tombstones = result.tombstones as Array<Record<string, unknown>>;
  for (const state of tombstones) assert.ok(!keys.has(state.trade_key as string));
});

test("effective trades of an empty batch is empty", () => {
  assert.deepEqual(effectiveTrades(run([])), []);
});
