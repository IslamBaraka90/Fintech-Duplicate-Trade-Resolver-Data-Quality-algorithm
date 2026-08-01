/**
 * Contract tests for the duplicate-trade lifecycle resolver.
 *
 * The shared fixture's 24 arrivals are the cross-language acceptance anchor. Arrival
 * order is deliberately different from source sequence, and every one of the
 * thirteen decision codes is exercised.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { POLICY_VERSION, resolveTrades, type TradeEvent } from "../src/duplicateResolver.ts";
import type { ResolutionResult } from "../src/lineage.ts";
import {
  EVENTS,
  EXPECTED_ACTIVE,
  EXPECTED_DECISIONS,
  EXPECTED_TOMBSTONES,
  events,
  resolve,
} from "./fixtures.ts";

const decisions = (result: ResolutionResult) => result.audit.map((row) => row.decision as string);
const run = (rows: TradeEvent[]) => resolveTrades(rows) as unknown as ResolutionResult;
const firstNew = () => events().find((e) => e.action === "NEW")!;

// --- the shared fixture ----------------------------------------------------- //
test("every arrival gets the expected decision", () => {
  assert.deepEqual(decisions(resolve()), EXPECTED_DECISIONS);
});

test("the active trade keys match", () => {
  assert.deepEqual(resolve().active.map((s) => s.trade_key), EXPECTED_ACTIVE);
});

test("the tombstone statuses match", () => {
  const tombstones = resolve().tombstones as Array<Record<string, unknown>>;
  assert.deepEqual(tombstones.map((s) => s.status), EXPECTED_TOMBSTONES);
});

test("one audit row per arrival in arrival order", () => {
  const result = resolve();
  assert.equal(result.audit.length, EVENTS.length);
  assert.deepEqual(result.audit.map((r) => r.arrival_index), EVENTS.map((_, i) => i));
});

test("the fixture exercises every decision code", () => {
  assert.equal(new Set(EXPECTED_DECISIONS).size, 13);
});

test("raw history retains every arrival untouched", () => {
  const history = resolve().raw_history as Array<Record<string, unknown>>;
  assert.equal(history.length, EVENTS.length);
  history.forEach((entry, index) => assert.deepEqual(entry.event, EVENTS[index]));
});

test("the policy version is stated", () => {
  assert.equal(resolve().policy_version, POLICY_VERSION);
  assert.equal(POLICY_VERSION, "synthetic-lifecycle-v2");
});

test("an empty batch resolves to nothing", () => {
  const result = run([]);
  assert.deepEqual(result.active, []);
  assert.deepEqual(result.audit, []);
  assert.deepEqual(result.pending, []);
});

// --- message identity vs trade identity ------------------------------------- //
test("a byte-identical replay is dropped", () => {
  const first = firstNew();
  const result = run([first, structuredClone(first)]);
  assert.deepEqual(decisions(result), ["APPLY_NEW", "DROP_REPLAY"]);
  assert.equal(result.active.length, 1);
});

test("a differing replay quarantines every variant", () => {
  const first = firstNew();
  const result = run([first, { ...structuredClone(first), price: (first.price as number) + 1 }]);
  assert.deepEqual(decisions(result), ["CONFLICT_EVENT_ID", "CONFLICT_EVENT_ID"]);
  assert.deepEqual(result.active, []);
});

test("a correction is a lifecycle not a duplicate", () => {
  const state = resolve().states[EXPECTED_ACTIVE[0]!]!;
  const chain = state.chain as string[];
  assert.equal(chain.length, 2);
  assert.equal(state.status, "ACTIVE");
  assert.notEqual(chain[0], chain[1]);
});

test("identity is scoped by source and session", () => {
  const first = firstNew();
  const result = run([first, { ...structuredClone(first), source_id: "SIP-Y" }]);
  assert.deepEqual(decisions(result), ["APPLY_NEW", "APPLY_NEW"]);
  assert.equal(result.active.length, 2);
});

test("a second NEW for one trade key is dropped", () => {
  const first = firstNew();
  const twin = {
    ...structuredClone(first),
    event_id: "OTHER",
    sequence: (first.sequence as number) + 100,
  };
  assert.deepEqual(decisions(run([first, twin])), ["APPLY_NEW", "DROP_DUPLICATE_KEY"]);
});

// --- ordering ---------------------------------------------------------------- //
test("arrival order differs from source order in the fixture", () => {
  const sequences = EVENTS.map((e) => e.sequence as number);
  assert.notDeepEqual(sequences, [...sequences].sort((a, b) => a - b));
});

test("reordering the arrivals does not change the outcome", () => {
  const baseline = resolve();
  const shuffled = run([...events()].reverse());
  assert.deepEqual(
    shuffled.active.map((s) => s.trade_key),
    baseline.active.map((s) => s.trade_key),
  );
  assert.deepEqual(shuffled.states, baseline.states);
});

test("two events sharing a source sequence are ambiguous", () => {
  const rows = events().slice(0, 2);
  rows[1] = { ...rows[1]!, sequence: rows[0]!.sequence };
  assert.ok(decisions(run(rows)).includes("CONFLICT_SEQUENCE"));
});

// --- references -------------------------------------------------------------- //
test("a reference to a missing event is held not dropped", () => {
  const result = resolve();
  const pending = result.pending as Array<Record<string, unknown>>;
  assert.equal(pending.length, 1);
  assert.equal(pending[0]!.ref_event_id, "MISSING");
  assert.ok(decisions(result).includes("PENDING_REFERENCE"));
});

test("a stale reference is rejected", () => {
  assert.ok(EXPECTED_DECISIONS.includes("REJECT_STALE_REFERENCE"));
});

test("a cross-key reference is rejected", () => {
  assert.ok(EXPECTED_DECISIONS.includes("REJECT_CROSS_KEY_REFERENCE"));
});

test("a NEW may not carry a reference", () => {
  assert.deepEqual(
    decisions(run([{ ...firstNew(), ref_event_id: "SOMETHING" }])),
    ["REJECT_INVALID"],
  );
});

for (const action of ["CORRECT", "CANCEL", "ERROR"] as const) {
  test(`a ${action} requires a reference`, () => {
    const first = firstNew() as Record<string, unknown>;
    const row = { ...first };
    delete row.price;
    delete row.size;
    Object.assign(row, { event_id: "X", action, sequence: 999 });
    assert.deepEqual(decisions(run([row as TradeEvent])), ["REJECT_INVALID"]);
  });
}

// --- terminal is terminal ---------------------------------------------------- //
test("a terminal trade is not reinstated", () => {
  assert.ok(EXPECTED_DECISIONS.includes("REJECT_TERMINAL"));
  const tombstones = resolve().tombstones as Array<Record<string, unknown>>;
  for (const state of tombstones) {
    assert.ok(["CANCELED", "ERRORED"].includes(state.status as string));
    assert.ok("tombstone" in state);
  }
});

test("a tombstone records what ended the trade", () => {
  const tombstones = resolve().tombstones as Array<Record<string, unknown>>;
  const tombstone = tombstones[0]!.tombstone as Record<string, unknown>;
  assert.ok(["CANCEL", "ERROR"].includes(tombstone.action as string));
  assert.ok(tombstone.event_id);
  assert.ok(tombstone.ref_event_id);
});

test("cancelled trades are absent from active", () => {
  const result = resolve();
  const active = new Set(result.active.map((s) => s.trade_key));
  const tombstones = result.tombstones as Array<Record<string, unknown>>;
  for (const state of tombstones) assert.ok(!active.has(state.trade_key));
});

// --- validation --------------------------------------------------------------- //
for (const field of [
  "source_id", "session_id", "instrument_id", "event_id", "trade_id", "receive_ts",
] as const) {
  test(`a missing ${field} is rejected not thrown`, () => {
    const rows = events();
    rows[0] = { ...rows[0]!, [field]: "" };
    const result = run(rows);
    assert.equal(result.audit[0]!.decision, "REJECT_INVALID");
    assert.equal(result.audit.length, rows.length);
  });
}

for (const [name, action] of Object.entries({ empty: "", buy: "BUY", spaced: "new ", null: null })) {
  test(`an unknown action is rejected (${name})`, () => {
    const rows = events();
    rows[0] = { ...rows[0]!, action } as TradeEvent;
    assert.equal(run(rows).audit[0]!.decision, "REJECT_INVALID");
  });
}

test("a lowercase action is normalized", () => {
  assert.equal(
    run([{ ...firstNew(), action: "new" } as TradeEvent]).audit[0]!.decision,
    "APPLY_NEW",
  );
});

for (const [name, sequence] of Object.entries({
  empty: "", negative: -1, text: "abc", null: null,
  fractional: 1.5, "numeric string": "5", bool: true,
})) {
  test(`a bad sequence is rejected (${name})`, () => {
    // Number.isInteger rejects all of these; the Python package was tightened to
    // match, because int(1.5) would silently truncate and reorder the replay.
    const rows = events();
    rows[0] = { ...rows[0]!, sequence } as TradeEvent;
    assert.equal(run(rows).audit[0]!.decision, "REJECT_INVALID");
  });
}

for (const [name, price] of Object.entries({
  zero: 0, negative: -1, text: "abc", null: null, inf: Infinity,
})) {
  test(`a bad price is rejected (${name})`, () => {
    const rows = events();
    const index = rows.findIndex((e) => e.action === "NEW");
    rows[index] = { ...rows[index]!, price } as TradeEvent;
    assert.equal(run(rows).audit[index]!.decision, "REJECT_INVALID");
  });
}

for (const [name, size] of Object.entries({ zero: 0, negative: -5, text: "abc", null: null })) {
  test(`a bad size is rejected (${name})`, () => {
    const rows = events();
    const index = rows.findIndex((e) => e.action === "NEW");
    rows[index] = { ...rows[index]!, size } as TradeEvent;
    assert.equal(run(rows).audit[index]!.decision, "REJECT_INVALID");
  });
}

test("a terminal action may not replace price or size", () => {
  const rows = events();
  const index = rows.findIndex((e) => e.action === "CANCEL");
  rows[index] = { ...rows[index]!, price: 1 } as TradeEvent;
  assert.equal(run(rows).audit[index]!.decision, "REJECT_INVALID");
});

for (const [name, value] of Object.entries({
  "date only": "2026-07-20", garbage: "not-a-time", empty: "",
})) {
  test(`a timestamp without an offset is rejected (${name})`, () => {
    const rows = events();
    rows[0] = { ...rows[0]!, receive_ts: value } as TradeEvent;
    assert.equal(run(rows).audit[0]!.decision, "REJECT_INVALID");
  });
}

test("input events are never mutated", () => {
  const rows = events();
  const before = JSON.stringify(rows);
  run(rows);
  assert.equal(JSON.stringify(rows), before);
});

test("every audit row carries a reason", () => {
  for (const row of resolve().audit) assert.ok(row.reason, row.decision as string);
});
