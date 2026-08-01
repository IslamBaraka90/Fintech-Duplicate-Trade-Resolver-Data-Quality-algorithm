/**
 * Reading the resolution: chains, rollups, and what is still missing.
 *
 * The resolver returns everything — every arrival, every decision, every version —
 * and that completeness is the point. It is also unreadable without help. These four
 * helpers answer the questions people actually bring to a resolution result.
 *
 * **"How did this trade end up at this price?"** `tradeLineage` reconstructs one
 * trade key's chain in applied order: the `NEW`, each `CORRECT`, and the terminal
 * `CANCEL` or `ERROR`, with the price and size in force after each step.
 *
 * **"Did anything go wrong?"** `decisionSummary` rolls the audit up and separates it
 * into three groups that call for different responses: applied, **dropped**
 * (duplicates and replays — expected, healthy), and **quarantined** (conflicts and
 * rejects — a feed problem someone owns).
 *
 * **"What am I still missing?"** `unresolvedReport` is the one that matters
 * operationally. A `PENDING_REFERENCE` is a correction whose target never arrived:
 * the trade you are holding is *known to be out of date*. Silence about that is far
 * more dangerous than a rejected message, because a pending correction looks like
 * nothing at all.
 *
 * **"What does the book look like now?"** `effectiveTrades` flattens the active
 * states into plain rows, with version depth carried along.
 *
 * Nothing here re-decides anything. The resolver owns the policy; these read it.
 */

export type Outcome = "applied" | "dropped" | "quarantined";

/** Decisions that changed the effective trade view. */
export const APPLIED_DECISIONS: ReadonlySet<string> = new Set([
  "APPLY_NEW",
  "APPLY_CORRECTION",
  "APPLY_CANCEL",
  "APPLY_ERROR",
]);

/** Decisions that discarded a message on purpose. Expected on any real feed. */
export const DROPPED_DECISIONS: ReadonlySet<string> = new Set([
  "DROP_REPLAY",
  "DROP_DUPLICATE_KEY",
]);

export type ResolutionResult = Record<string, unknown> & {
  audit: Array<Record<string, unknown>>;
  states: Record<string, Record<string, unknown>>;
  active: Array<Record<string, unknown>>;
  versions?: Array<Record<string, unknown>>;
  pending?: Array<Record<string, unknown>>;
};

export interface LineageStep {
  event_id: string;
  action: string;
  ref_event_id: string | null;
  sequence: number;
  decision: string;
  /** Price and size in force *after* this step. */
  price: number | null;
  size: number | null;
  head_before: string | null;
  head_after: string | null;
}

export interface TradeLineage {
  trade_key: string;
  status: string;
  steps: LineageStep[];
  /** How many applied versions the trade went through. 1 = never corrected. */
  version_count: number;
  correction_count: number;
  final_price: number | null;
  final_size: number | null;
  terminal_event_id: string | null;
}

export interface DecisionSummary {
  total_arrivals: number;
  applied: number;
  dropped: number;
  quarantined: number;
  by_decision: Record<string, number>;
  quarantined_rows: Array<Record<string, unknown>>;
}

export interface UnresolvedItem {
  event_key: string;
  trade_key: string;
  action: string;
  ref_event_id: string;
  /** True when the trade key has an effective state that this would have changed. */
  affects_effective_trade: boolean;
}

export interface UnresolvedReport {
  pending_count: number;
  /** Trade keys whose current effective value is known to be superseded. */
  stale_trade_keys: string[];
  items: UnresolvedItem[];
}

export interface EffectiveTrade {
  trade_key: string;
  source_id: string;
  session_id: string;
  instrument_id: string;
  trade_id: string;
  price: number;
  size: number;
  head_event_id: string;
  version_count: number;
}

function assertResult(result: ResolutionResult): ResolutionResult {
  if (
    result === null ||
    typeof result !== "object" ||
    !Array.isArray(result.audit) ||
    typeof result.states !== "object"
  ) {
    throw new TypeError("result must come from resolveTrades().");
  }
  return result;
}

/**
 * Classify a decision code as applied, dropped, or quarantined.
 *
 * Dropped and quarantined are not the same thing and must never be reported
 * together: a dropped replay is a healthy feed doing its job, a quarantined conflict
 * is a feed contradicting itself.
 */
export function outcomeOf(decision: string): Outcome {
  if (APPLIED_DECISIONS.has(decision)) return "applied";
  if (DROPPED_DECISIONS.has(decision)) return "dropped";
  return "quarantined";
}

/**
 * Reconstruct one trade's applied chain, in order, with values at each step.
 *
 * Only *applied* versions appear — a rejected correction is in the audit, not in the
 * lineage, because it never formed part of the trade's history.
 */
export function tradeLineage(result: ResolutionResult, tradeKey: string): TradeLineage {
  const payload = assertResult(result);
  const state = payload.states[tradeKey];
  if (state === undefined) {
    throw new Error(`no trade key ${JSON.stringify(tradeKey)} in this resolution`);
  }

  const steps: LineageStep[] = [];
  let price: number | null = null;
  let size: number | null = null;

  for (const version of payload.versions ?? []) {
    if (version.trade_key !== tradeKey) continue;
    if (outcomeOf(version.decision as string) !== "applied") continue;
    if (version.action === "NEW" || version.action === "CORRECT") {
      price = (version.price as number | undefined) ?? null;
      size = (version.size as number | undefined) ?? null;
    }
    steps.push({
      event_id: version.event_id as string,
      action: version.action as string,
      ref_event_id: (version.ref_event_id as string | undefined) ?? null,
      sequence: version.sequence as number,
      decision: version.decision as string,
      price,
      size,
      head_before: (version.head_before as string | undefined) ?? null,
      head_after: (version.head_after as string | undefined) ?? null,
    });
  }

  const status = state.status as string;
  const terminal = steps.find((step) => step.action === "CANCEL" || step.action === "ERROR");

  return {
    trade_key: tradeKey,
    status,
    steps,
    version_count: steps.length,
    correction_count: steps.filter((step) => step.action === "CORRECT").length,
    final_price: status === "ACTIVE" ? ((state.price as number | undefined) ?? null) : price,
    final_size: status === "ACTIVE" ? ((state.size as number | undefined) ?? null) : size,
    terminal_event_id: terminal ? terminal.event_id : null,
  };
}

/**
 * Roll the audit up into applied / dropped / quarantined.
 *
 * The three-way split is the useful one. A batch with hundreds of `DROP_REPLAY` and
 * zero quarantines is a healthy feed after a reconnect; a batch with one
 * `CONFLICT_EVENT_ID` is a feed that contradicted itself and needs an owner.
 */
export function decisionSummary(result: ResolutionResult): DecisionSummary {
  const payload = assertResult(result);
  const counts: Record<string, number> = {};
  const totals = { applied: 0, dropped: 0, quarantined: 0 };
  const quarantinedRows: Array<Record<string, unknown>> = [];

  for (const row of payload.audit) {
    const decision = row.decision as string;
    counts[decision] = (counts[decision] ?? 0) + 1;
    const outcome = outcomeOf(decision);
    totals[outcome] += 1;
    if (outcome === "quarantined") quarantinedRows.push(row);
  }

  return {
    total_arrivals: payload.audit.length,
    applied: totals.applied,
    dropped: totals.dropped,
    quarantined: totals.quarantined,
    by_decision: Object.fromEntries(
      Object.entries(counts).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)),
    ),
    quarantined_rows: quarantinedRows,
  };
}

/**
 * List the corrections whose target never arrived.
 *
 * `affects_effective_trade` is the flag to alert on: it means a trade you are
 * currently publishing has a correction waiting that this batch could not apply. The
 * value you hold is *known* to be superseded, and only the pending list says so —
 * the trade itself looks perfectly resolved.
 */
export function unresolvedReport(result: ResolutionResult): UnresolvedReport {
  const payload = assertResult(result);
  const items: UnresolvedItem[] = [];
  const stale: string[] = [];

  for (const entry of payload.pending ?? []) {
    const tradeKey = entry.trade_key as string;
    const state = payload.states[tradeKey];
    const affects = state !== undefined && state.status === "ACTIVE";
    if (affects && !stale.includes(tradeKey)) stale.push(tradeKey);
    items.push({
      event_key: entry.event_key as string,
      trade_key: tradeKey,
      action: entry.action as string,
      ref_event_id: entry.ref_event_id as string,
      affects_effective_trade: affects,
    });
  }

  return {
    pending_count: items.length,
    stale_trade_keys: stale.sort(),
    items,
  };
}

/**
 * Flatten the active states into the plain rows most callers want.
 *
 * `version_count` travels with each row so a heavily-corrected trade is visible as
 * one — a price restated four times deserves a second look even when the final value
 * is perfectly valid.
 */
export function effectiveTrades(result: ResolutionResult): EffectiveTrade[] {
  const payload = assertResult(result);
  return payload.active.map((state) => ({
    trade_key: state.trade_key as string,
    source_id: state.source_id as string,
    session_id: state.session_id as string,
    instrument_id: state.instrument_id as string,
    trade_id: state.trade_id as string,
    price: state.price as number,
    size: state.size as number,
    head_event_id: state.head_event_id as string,
    version_count: (state.chain as string[]).length,
  }));
}
