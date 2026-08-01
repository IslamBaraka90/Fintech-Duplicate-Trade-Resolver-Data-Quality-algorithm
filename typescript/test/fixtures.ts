/** Shared fixture access. The same JSON backs the Python suite. */

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { resolveTrades, type TradeEvent } from "../src/duplicateResolver.ts";
import type { ResolutionResult } from "../src/lineage.ts";

export const FIXTURE = JSON.parse(
  readFileSync(fileURLToPath(new URL("./fixtures/fixtures.json", import.meta.url)), "utf8"),
);
export const EVENTS = FIXTURE.events as TradeEvent[];
export const EXPECTED_DECISIONS = FIXTURE.expected_decisions as string[];
export const EXPECTED_ACTIVE = FIXTURE.expected_active_trade_keys as string[];
export const EXPECTED_TOMBSTONES = FIXTURE.expected_tombstone_statuses as string[];

export const events = (): TradeEvent[] => structuredClone(EVENTS);

export const resolve = (rows?: TradeEvent[]): ResolutionResult =>
  resolveTrades(rows ?? events()) as unknown as ResolutionResult;
