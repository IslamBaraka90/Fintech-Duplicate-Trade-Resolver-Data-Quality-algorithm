# Fintech Duplicate-Trade Resolver — Data Quality Algorithm

> A canonical, well-specified, **cross-language (Python + TypeScript)** reference
> implementation of duplicate-trade resolution. A feed doesn't deliver trades — it
> delivers **messages about** trades, and the same trade arrives many times. The
> whole algorithm turns on separating **message identity** (`event_id`) from **trade
> identity** (`trade_id`): a repeat of the first is a duplicate, a second of the
> latter is a *lifecycle*. Replays are proved byte-identical or quarantined, replay
> is by source sequence not arrival order, and every arrival keeps an audited
> decision.

<p>
  <img alt="Python" src="https://img.shields.io/badge/python-3.10%2B-blue">
  <img alt="TypeScript" src="https://img.shields.io/badge/typescript-5.7%2B-3178c6">
  <img alt="License" src="https://img.shields.io/badge/license-MIT-green">
  <img alt="Tests" src="https://img.shields.io/badge/tests-98%20py%20%2F%2097%20ts-brightgreen">
</p>

**📖 Full article (canonical):** **[Duplicate-Trade Resolver — The Fintech Builder](https://thefintechbuilder.com/market-data-engineering/cleaning-and-validation/duplicate-trade-resolver/)**

This repository is the runnable, production-oriented companion to that article.
The article teaches the concept; this repo is the code you install and build on.

🧭 **Browse all algorithms:** [Awesome FinTech Algorithms](https://github.com/IslamBaraka90/Fintech-Algorithms-Awesome) — the full index of the library.
🗂️ **This algorithm's domain:** [Market Data Engineering](https://thefintechbuilder.com/domains/market-data-engineering/) › **Cleaning and Validation**
📥 **Just want to call it?** It also ships in the [`fintech-algorithms`](https://www.npmjs.com/package/fintech-algorithms) npm package — see [Two ways to use this](#two-ways-to-use-this).

| | |
|---|---|
| **Catalog topic** | `D01-F02-A05` |
| **Domain** | D01 — Market Data Engineering |
| **Family** | D01-F02 — Cleaning and Validation |
| **Difficulty** | 3 / 5 |
| **Languages** | Python, TypeScript |

---

## Table of contents

- [Message identity is not trade identity](#message-identity-is-not-trade-identity)
- [A replay is proved, not assumed](#a-replay-is-proved-not-assumed)
- [Arrival order is not source order](#arrival-order-is-not-source-order)
- [References must point at the current version](#references-must-point-at-the-current-version)
- [Terminal is terminal — a stated policy](#terminal-is-terminal--a-stated-policy)
- [Decision codes](#decision-codes)
- [Two ways to use this](#two-ways-to-use-this)
- [Install](#install)
- [Quickstart](#quickstart)
- [Worked example (exact)](#worked-example-exact)
- [Lineage: reading the resolution](#lineage-reading-the-resolution)
- [Event & result shapes](#event--result-shapes)
- [API reference](#api-reference)
- [Edge cases & limitations](#edge-cases--limitations)
- [Testing](#testing)
- [Related algorithms](#related-algorithms)
- [License](#license)

---

## Message identity is not trade identity

This is the distinction everything else rests on:

| | identifies | a repeat means |
|---|---|---|
| `event_id` | one **message** | a duplicate — drop it |
| `trade_id` | one **trade** | a *lifecycle* — a correction, cancel, or bust |

A `NEW` followed by a `CORRECT` carries **two** `event_id`s and **one** `trade_id`.
Deduplicating on `trade_id` would throw the correction away; deduplicating on
`event_id` alone would let a replayed correction apply twice.

Both are scoped by `source_id` **and** `session_id`, because `E01` from two venues
is two different messages:

```
same event_id from SIP-X and SIP-Y -> ['APPLY_NEW', 'APPLY_NEW']   two trades, not one
```

## A replay is proved, not assumed

Two messages sharing a scoped `event_id` are only treated as one if their
**normalized payloads are byte-identical**. If they differ, the resolver does not
pick a winner:

```
same event_id, identical payload:
  ['APPLY_NEW', 'DROP_REPLAY']        one message, seen twice

same event_id, DIFFERENT payload:
  ['CONFLICT_EVENT_ID', 'CONFLICT_EVENT_ID']
  -> the feed contradicted itself; every variant is quarantined rather than guessed
```

Both variants are quarantined and neither becomes an effective trade. Choosing
"the later one" or "the first one" would be inventing a trade from contradictory
evidence — and doing it silently.

## Arrival order is not source order

Messages are replayed in **`sequence`** order, not the order they showed up, so a
correction that arrives before its `NEW` still applies correctly. The fixture's
arrivals are deliberately shuffled, and the suite asserts the property directly:

```python
resolve_trades(events) == resolve_trades(list(reversed(events)))   # same states
```

Two events claiming the same source sequence are `CONFLICT_SEQUENCE` — the ordering
is genuinely ambiguous, and any choice would be arbitrary.

## References must point at the current version

A `CORRECT`, `CANCEL`, or `ERROR` names the version it supersedes. Four distinct
failures, four distinct codes:

| the reference… | code |
|---|---|
| has not arrived (yet?) | `PENDING_REFERENCE` — **held**, not dropped |
| points at a superseded version | `REJECT_STALE_REFERENCE` |
| points at a different trade key | `REJECT_CROSS_KEY_REFERENCE` |
| is missing entirely on a non-`NEW` | `REJECT_INVALID` |

`PENDING_REFERENCE` is held rather than dropped because the target message may
simply be late — and because a correction you cannot apply is information you badly
need. See [the unresolved report](#lineage-reading-the-resolution).

## Terminal is terminal — a stated policy

`CANCEL` and `ERROR` create a tombstone, and this package does not reinstate a
cancelled trade (`REJECT_TERMINAL`).

That is a **policy**, published in `POLICY_VERSION`, not a law of markets. A venue
that permits reinstatement needs a feed adapter that says so explicitly, rather than
inheriting this one silently — which is precisely why the version string is on every
result.

## Decision codes

Thirteen outcomes, and the three-way grouping is what makes them actionable:

**Applied** — changed the effective view: `APPLY_NEW`, `APPLY_CORRECTION`,
`APPLY_CANCEL`, `APPLY_ERROR`.

**Dropped** — discarded on purpose: `DROP_REPLAY`, `DROP_DUPLICATE_KEY`. Expected on
any real feed after a reconnect. **Healthy.**

**Quarantined** — everything else: `CONFLICT_EVENT_ID`, `CONFLICT_SEQUENCE`,
`REJECT_INVALID`, `REJECT_TERMINAL`, `REJECT_STALE_REFERENCE`,
`REJECT_CROSS_KEY_REFERENCE`, `PENDING_REFERENCE`. **Someone owns this.**

Reporting dropped and quarantined together is the mistake: hundreds of
`DROP_REPLAY` is a feed doing its job, while a single `CONFLICT_EVENT_ID` is a feed
contradicting itself.

## Two ways to use this

| | [`fintech-algorithms`](https://www.npmjs.com/package/fintech-algorithms) (npm) | this repo |
|---|---|---|
| Scope | the whole library, one install | this algorithm, in depth |
| Languages | TypeScript | Python **and** TypeScript |
| Surface | `resolveTrades()` | the resolver **plus** the lineage module |
| Best for | calling it in an app | reading, porting, extending, or auditing it |

```ts
// the fast path
import { resolveTrades } from "fintech-algorithms/market-data-engineering/cleaning-and-validation/duplicate-trade-resolver";
```

## Install

**Python**

```bash
pip install fintech-duplicate-resolver
```

**TypeScript / JavaScript (Node ≥ 20)**

```bash
npm install fintech-duplicate-resolver
```

## Quickstart

**Python**

```python
from fintech_duplicate_resolver import (
    decision_summary, effective_trades, resolve_trades, unresolved_report,
)

result = resolve_trades(arrivals)

publish(effective_trades(result))                       # the book
summary = decision_summary(result)
if summary["quarantined"]:
    escalate(summary["quarantined_rows"])               # a feed problem
if unresolved_report(result)["stale_trade_keys"]:
    alert("publishing values known to be superseded")   # the dangerous one
```

**TypeScript**

```ts
import { resolveTrades, effectiveTrades } from "fintech-duplicate-resolver";

const result = resolveTrades(arrivals);
publish(effectiveTrades(result));
```

## Worked example (exact)

24 arrivals, deliberately shuffled, exercising **all thirteen** decision codes:

```
applied      11   changed the effective trade view
dropped       2   duplicates and replays - a healthy feed
quarantined  11   conflicts and rejects - someone owns this
```

Resolving to one active trade, four tombstones, and one pending reference. Both
suites assert the full 24-decision list, the active trade keys, and the tombstone
statuses.

## Lineage: reading the resolution

This repo's "beyond the tutorial" surface. The resolver returns *everything* — every
arrival, decision, and version — and that completeness is the point. It is also
unreadable without help.

| helper | answers |
|---|---|
| `trade_lineage` | how did this trade end up at this price? |
| `decision_summary` | did anything go wrong — and is it my problem? |
| `unresolved_report` | **what am I still missing?** |
| `effective_trades` | what does the book look like now? |

**The lineage** is the artifact a reconciliation break needs:

```
lineage of SIP-X|2026-07-20|XYZ|T5  (ACTIVE, 1 correction):
  seq  12  NEW      E12    -> 80.0 x 30
  seq  13  CORRECT  E13    -> 80.5 x 32
```

Only *applied* versions appear — a rejected correction is in the audit, not in the
history, because it never formed part of the trade.

**The unresolved report is the one that matters operationally.** A pending
correction looks like nothing at all: the trade resolves cleanly, publishes
cleanly, and is *known to be wrong*.

```
with an orphaned correction on the live trade:
  stale_trade_keys = ['SIP-X|2026-07-20|XYZ|T5']
  -> you are publishing a value you KNOW is superseded
```

`affects_effective_trade` is the flag to alert on — it distinguishes a pending
correction against a dead trade (harmless) from one against a trade you are
currently publishing (not).

## Event & result shapes

**Event:** `source_id`, `session_id`, `instrument_id`, `event_id`, `trade_id`,
`action` (`NEW` | `CORRECT` | `CANCEL` | `ERROR`), `receive_ts` (with a UTC offset),
`sequence` (a non-negative **integer**), `ref_event_id` (required except on `NEW`,
forbidden on it), and `price` / `size` on `NEW` and `CORRECT` only.

**Result:** `policy_version`, `active[]`, `states{}`, `tombstones[]`, `pending[]`,
`versions[]`, `raw_history[]`, `audit[]` — one audit row per arrival, in arrival
order, each with a decision and a reason.

## API reference

| Purpose | Python | TypeScript |
|---|---|---|
| Resolve a batch | `resolve_trades(events)` | `resolveTrades(events)` |
| One trade's chain | `trade_lineage(result, key)` | `tradeLineage(result, key)` |
| Decision rollup | `decision_summary(result)` | `decisionSummary(result)` |
| What is missing | `unresolved_report(result)` | `unresolvedReport(result)` |
| The book | `effective_trades(result)` | `effectiveTrades(result)` |
| Classify a code | `outcome_of(decision)` | `outcomeOf(decision)` |

## Edge cases & limitations

- **Nothing raises on bad data.** A malformed arrival becomes `REJECT_INVALID` with
  a reason, so one bad row cannot abort the batch — and cannot pass unnoticed.
- **`action` is upper-cased** before matching, so `"new"` resolves as `NEW`. Nothing
  else is coerced.
- **`sequence` must be a real integer.** See the parity note below.
- **A second `NEW` for one trade key is `DROP_DUPLICATE_KEY`**, not a second trade.
- **A terminal action may not carry `price` or `size`** — a cancel does not restate.
- **The identity scheme is this package's choice.** A real feed adapter must map its
  venue's fields and lifecycle rules onto this contract; `POLICY_VERSION` exists so
  that mapping is explicit.
- **Pending references are not retried across batches.** Feed the next batch
  together with the unresolved arrivals if you want them to settle.

## Testing

**Python** (98 tests)

```bash
cd python && pip install -e ".[dev]" && pytest
```

**TypeScript** (97 tests, zero runtime dependencies)

```bash
cd typescript && npm install && npm test && npm run build
```

Both suites walk the same `fixtures.json` and assert the full 24-decision list, the
active trade keys, and the tombstone statuses — plus that reversing the arrivals
produces identical state.

> **Parity fix.** While porting, the two implementations were found to disagree:
> Python's `int(1.5)` silently truncated a fractional `sequence` to `1` while
> TypeScript's `Number.isInteger` rejected it. A truncated sequence **reorders the
> entire replay**, which is the one thing this resolver exists to get right. Python
> was tightened to match, and both suites now assert the refusal.

## Related algorithms

The **D01-F02 Cleaning and Validation** family:

- `A01` [OHLC Validator](https://github.com/IslamBaraka90/Fintech-OHLC-Consistency-Validator-Data-Quality-algorithm) — is this bar internally consistent?
- `A02` [Hampel](https://github.com/IslamBaraka90/Fintech-Hampel-Bad-Tick-Filter-Data-Quality-algorithm) — does this tick disagree with its neighbours?
- `A03` [MAD](https://github.com/IslamBaraka90/Fintech-MAD-Median-Absolute-Deviation-Outlier-Filter-algorithm) — does this value disagree with its peers?
- `A04` [Stale-Quote](https://github.com/IslamBaraka90/Fintech-Stale-Quote-Detector-Data-Quality-algorithm) — is this quote still current?
- **`A05` Duplicate-Trade** — **have I seen this trade before?**

Full index: **[Awesome FinTech Algorithms](https://github.com/IslamBaraka90/Fintech-Algorithms-Awesome)**.

## License

[MIT](./LICENSE) © The Fintech Builder. Part of the
[100 FinTech Algorithms](https://thefintechbuilder.com) library.
