/**
 * Fintech Duplicate-Trade Resolver — message identity vs trade lifecycle.
 *
 * A trade feed delivers *messages about* trades, and the same trade arrives many
 * times. The resolver separates two ideas that look alike — `event_id` identifies a
 * **message** (a repeat is a duplicate) while `trade_id` identifies a **trade** (a
 * NEW then a CORRECT is a lifecycle) — both scoped by source and session.
 *
 * A replay is **proved** byte-identical or every variant is quarantined; **arrival
 * order is not source order**, so messages replay by `sequence`; a reference must
 * point at the **current** version; and **terminal is terminal** by this package's
 * stated `POLICY_VERSION`.
 *
 * `lineage.ts` reads the result: per-trade chains, a three-way decision rollup, and
 * the pending report that says which trades you are publishing stale.
 *
 * Companion article (canonical):
 * https://thefintechbuilder.com/market-data-engineering/cleaning-and-validation/duplicate-trade-resolver/
 * Catalog topic id: D01-F02-A05
 */

export {
  POLICY_VERSION,
  resolveTrades,
  type Action,
  type TradeEvent,
} from "./duplicateResolver.ts";

export {
  APPLIED_DECISIONS,
  DROPPED_DECISIONS,
  decisionSummary,
  effectiveTrades,
  outcomeOf,
  tradeLineage,
  unresolvedReport,
  type DecisionSummary,
  type EffectiveTrade,
  type LineageStep,
  type Outcome,
  type ResolutionResult,
  type TradeLineage,
  type UnresolvedItem,
  type UnresolvedReport,
} from "./lineage.ts";
