# ADR-0004: the store keeps every report, the default read stays weekly

**Status:** proposed, 2026-12-14
**Context:** CFTC release 9316-26 (2026-10-27), and
[the impact assessment](../handoffs/2026-10-28-cot-semiweekly-impact.md)
**Supersedes:** nothing.

## Decision, in one line

From the release of Wednesday 2026-12-16 the CFTC publishes two Commitments of Traders
reports a week. cotdata **stores both**, and `get_cot` **returns one row a week unless the
caller asks for more** (`cadence="all"`).

## Context

Until 2026-12-11 there was one report a week, Tuesday-dated and released Friday. From
2026-12-16 there are two: a Monday snapshot released Wednesday and a Wednesday snapshot
released Friday, on both the futures-only and the combined basis. Holiday weeks carry one.

Nothing in the producer or the store cares: the per-code Parquet files take whatever report
dates the CFTC supplies. The consumers care a great deal, and silently. Every lookback in
`cotmetrics` is a row count (`rolling(window=52)`, labelled "1-years" in `params.yaml`), so two
rows a week halves the calendar span of every window. Measured before the cutover on two
copies of the live store holding identical positions at the two cadences
(`npf/scripts/cot_semiweekly_rehearsal.py`, newest report 2026-12-08):

| design | cells compared | moved more than 10 points | Friday job |
|---|---|---|---|
| last four weeks rewritten as Monday plus Wednesday rows | 2056 | 147 (max 68.0) | exit 0, a setup added (YM) |
| four future weeks, ungated | 2056 | 141 (max 61.0) | exit 0 |
| four future weeks, read through this gate | 2056 | **0** | exit 0, identical |

No error at any point. The failure is a clean run that means something else.

## Decision

1. **The store is complete.** The producer writes every report the CFTC publishes. Nothing
   is filtered at ingest, so the second observation is there for whoever studies it, and the
   vintage layer captures both statics.
2. **`get_cot(..., cadence="weekly")` is the default** and returns one row a week, which is
   what its docstring has always promised. `cadence="all"` returns every stored report. The
   argument is keyword-only.
3. **The weekly row is the Friday-released Wednesday snapshot.** For report dates on or after
   2026-12-14, Monday-dated rows are left out (`cot.weekly_view`). Friday is when the weekly
   report has always arrived, so every Friday job keeps its rhythm.
4. **The rule is dated.** Holiday weeks have always produced Monday-dated reports (702
   market-rows across the futures-only files since 2004, and no week with two reports), so a
   bare weekday test would delete history.
5. **A returned row is never withdrawn.** "The latest row of each week" was rejected because
   it returns the Monday row from Wednesday to Friday and then replaces it. A consumer that
   logs decisions (livebook) treats a restated value as an anomaly, correctly.
6. **The filter runs per listing, before stitching and summing**, so what a summed market
   recomputes (`Change_in_*` as a difference of sums) is week over week on the weekly read.

## Alternatives rejected

- **Filter at the producer.** Loses data nothing else in the stack can restore cheaply, and
  makes the store disagree with the CFTC's own files.
- **Filter in each consumer.** Seven call sites across two repos today (four in cotmetrics,
  three in npf), and the next one written would have to know to do it.
- **Return everything and convert the consumers' windows to calendar time.** Probably where
  this ends up, but it changes every historical index value by a little and needs its own
  decision in cotmetrics. It is not something to do in the two days before a cutover.

## Consequences

- Consumers need no change and see no change in kind: one row a week, row-counted windows
  meaning what they meant. cotdata's dependency floor in the consumers does not move.
- The weekly series is not perfectly continuous, and cannot be, because Tuesday snapshots no
  longer exist. The cutover week has an 8-day gap (Tuesday 12-08 to Wednesday 12-16), the
  snapshot is a day later in the week, and a consumer that joins prices to a Tuesday-ending
  weekly bar now joins a bar that ends the day BEFORE the snapshot.
- A 3-day release lag applied to a Wednesday snapshot lands on a Saturday. That is never
  early, so it is not look-ahead, but it is one session later than the lag the data now
  supports. Making the lag a function of report date is consumer work.
- `status.json`'s `newest_data` is deliberately NOT gated: it is the producer's delivery
  signal and must move when the Monday report lands. A consumer that reads it as "the newest
  week" will name a Monday that the weekly read does not return.
- A holiday week whose Wednesday snapshot is never published has no weekly row. That is the
  existing missed-report-week case, not a new one.
- `Change_in_*` columns the CFTC supplies are passed through as published. Whether they are
  report over report or week over week after the cutover is unverified until the first files
  arrive.

## Not decided here

Whether the second observation is worth anything, whether the weekly row should eventually be
the Monday one, and how the consumers' windows, price alignment and release lag should adapt.
Each is a research or design question for the consumer that owns it.
