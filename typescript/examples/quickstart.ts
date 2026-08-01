/**
 * Quickstart: message identity vs trade identity, and what is still missing.
 *
 * Run:  node --experimental-strip-types examples/quickstart.ts
 */

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { resolveTrades, type TradeEvent } from "../src/duplicateResolver.ts";
import {
  decisionSummary,
  effectiveTrades,
  tradeLineage,
  unresolvedReport,
  type ResolutionResult,
} from "../src/lineage.ts";

const FIXTURE = JSON.parse(
  readFileSync(fileURLToPath(new URL("../test/fixtures/fixtures.json", import.meta.url)), "utf8"),
);
const EVENTS = FIXTURE.events as TradeEvent[];
const run = (rows: TradeEvent[]) => resolveTrades(rows) as unknown as ResolutionResult;
const pad = (value: unknown, width: number) => String(value).padStart(width);
const padEnd = (value: unknown, width: number) => String(value).padEnd(width);

// 1) A replay is the same MESSAGE twice; a correction is the same TRADE twice.
const first = EVENTS.find((e) => e.action === "NEW")!;
const replay = run([first, structuredClone(first)]);
console.log("same event_id, identical payload:");
console.log(`  [${replay.audit.map((a) => a.decision)}]  -> one message, seen twice`);

const conflicting = run([
  first,
  { ...structuredClone(first), price: (first.price as number) + 1 },
]);
console.log("same event_id, DIFFERENT payload:");
console.log(`  [${conflicting.audit.map((a) => a.decision)}]`);
console.log("  -> the feed contradicted itself; every variant is quarantined rather than guessed");

// 2) Arrival order is not source order.
const sequences = EVENTS.map((e) => e.sequence as number);
const sorted = [...sequences].sort((a, b) => a - b);
console.log(
  `\narrival sequences: [${sequences.slice(0, 8)}]...  ` +
    `(sorted? ${JSON.stringify(sequences) === JSON.stringify(sorted)})`,
);
const forward = run(structuredClone(EVENTS));
const backward = run([...structuredClone(EVENTS)].reverse());
console.log(
  `  same result from reversed arrivals: ` +
    `${JSON.stringify(forward.states) === JSON.stringify(backward.states)}`,
);

// 3) The three-way split. Dropped and quarantined are NOT the same thing.
const summary = decisionSummary(forward);
console.log(`\n${summary.total_arrivals} arrivals:`);
console.log(`  applied     ${pad(summary.applied, 3)}   changed the effective trade view`);
console.log(`  dropped     ${pad(summary.dropped, 3)}   duplicates and replays - a healthy feed`);
console.log(`  quarantined ${pad(summary.quarantined, 3)}   conflicts and rejects - someone owns this`);
for (const [decision, count] of Object.entries(summary.by_decision)) {
  console.log(`    ${padEnd(decision, 28)} ${count}`);
}

// 4) How did this trade reach this price?
const key = forward.active[0]!.trade_key as string;
const lineage = tradeLineage(forward, key);
console.log(`\nlineage of ${key}  (${lineage.status}, ${lineage.correction_count} correction):`);
for (const step of lineage.steps) {
  console.log(
    `  seq ${pad(step.sequence, 3)}  ${padEnd(step.action, 8)} ${padEnd(step.event_id, 6)} ` +
      `-> ${step.price} x ${step.size}`,
  );
}

// 5) The effective book.
console.log("\neffective trades:");
for (const trade of effectiveTrades(forward)) {
  console.log(
    `  ${trade.instrument_id} ${trade.trade_id}  ${trade.price} x ${trade.size}  ` +
      `(${trade.version_count} version(s), head ${trade.head_event_id})`,
  );
}

// 6) What is still missing — the operationally critical part.
const report = unresolvedReport(forward);
console.log(`\nunresolved: ${report.pending_count} pending reference(s)`);
for (const item of report.items) {
  console.log(
    `  ${item.action} -> ref '${item.ref_event_id}' never arrived  ` +
      `(affects a published trade: ${item.affects_effective_trade})`,
  );
}
console.log("  -> a pending correction looks like nothing at all; only this report shows it");

// 7) A pending correction on a LIVE trade is the alert condition.
const rows = structuredClone(EVENTS);
const tradeId = key.split("|").at(-1)!;
const activeNew = rows.find((e) => e.action === "NEW" && e.trade_id === tradeId)!;
const orphan = { ...structuredClone(activeNew) } as Record<string, unknown>;
delete orphan.price;
delete orphan.size;
Object.assign(orphan, {
  event_id: "ORPHAN",
  action: "CORRECT",
  ref_event_id: "NEVER-ARRIVED",
  sequence: 900,
  price: 99,
  size: 1,
});
rows.push(orphan as TradeEvent);
const stale = unresolvedReport(run(rows));
console.log("\nwith an orphaned correction on the live trade:");
console.log(`  stale_trade_keys = [${stale.stale_trade_keys}]`);
console.log("  -> you are publishing a value you KNOW is superseded");
