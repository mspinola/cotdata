# COT goes semiweekly: impact assessment across the stack

**Status:** OPEN. Step 1 of the readiness plan (the weekly gate) is BUILT, see amendment 3. Cutover is 2026-12-16.
**Date:** 2026-10-28
**Trigger:** CFTC release 9316-26, 2026-10-27.
**Scope:** cotdata, cotmetrics, cotmetrics-config, npf, livebook, cot-analyzer, crucible,
crucible-stack, producer-scheduler.

## 1. What CFTC actually announced

From the release, plus independent reporting (Bloomberg Law, World-Grain) used only to
pin the parts the release leaves vague:

| | now | after |
|---|---|---|
| as-of date | Tuesday | Monday and Wednesday |
| release | Friday 15:30 ET | Wednesday and Friday, both 15:30 ET |
| latency | 3 days | 2 days |
| cadence | 1 per week | 2 per week |

Timing: "by the end of 2026", and reporting points at December. The release gives no
start date, so **treat the date as unknown and the content as near-certain**.

### 1.1 Open questions, none answerable from the release

These change the size of the job and should be chased before anything is built.

1. **Which reports.** The release says "the COT Report" (singular) but motivates the
   change entirely by "agricultural markets" and "feedback from the agricultural
   community". Whether Legacy, Disaggregated, TFF and Supplemental all go semiweekly, or
   only the ag subset, is unstated. If it is a subset, the store holds two cadences at
   once and every cross-report comparison inherits a cadence mismatch on top of the
   futures-only versus combined mismatch already documented in
   `docs/design/cross-report-comparability.md`.
2. **File layout.** Whether the two weekly releases land in the same annual file with two
   report dates per week, or in separate files, decides whether `providers/cftc.py` needs
   anything at all.
3. **The weekly static.** `vintage.WEEKLY_STATIC` covers exactly one report date and is
   overwritten in place. Under semiweekly it is presumably overwritten twice a week. If
   so the daily 17:00 capture still catches both, and `published` provenance coverage
   actually improves. Worth confirming rather than assuming.
4. **History.** Whether anything before the cutover is restated (almost certainly not,
   but a restatement would be a vintage event, which is what that subsystem exists for).
5. **Holidays.** Reported as "shifts to next business day", which is the existing rule,
   but now applies to two anchors instead of one.

## 2. The one thing that matters most

Everything below is tractable plumbing except this.

**The historical series is weekly and the live series is semiweekly, and the stack's
lookback windows are counted in ROWS, not in calendar time.**

`cotmetrics.indicators.calculate_range_index` is a positional
`series.rolling(window=52)` (`cotmetrics/src/cotmetrics/indicators.py:322,341`). Its own
docstring calls the window "rolling lookback in weeks (Keenan default 52 = one year)".
After the cutover, 52 rows is six months, not one year. The config says so out loud:
`cotmetrics-config/params.yaml` carries `lookbacks: [["6-months", 26], ["1-years", 52]]`,
where the labels are calendar and the values are row counts. Those labels become false at
the cutover.

So does `FLOW_Z_WEEKS = 52` (`cotmetrics/src/cotmetrics/constants.py:98`) and every
`window=52` call in `cotmetrics/src/cotmetrics/signals.py` (the 52-week range indices for
concentration, clustering, position size, price, and the decile variant at line 854).

This is not a bug that appears at the cutover. It is a **regime break in the middle of
every rolling window that spans it**, and for 52 rows after the cutover every index is
computed on a window that is part weekly and part semiweekly. The windows do not become
wrong on day one and right later. They become wrong on day one and stay wrong in a
different way.

Three candidate responses, in increasing order of work and correctness:

- **Resample to weekly at the read seam.** Keep one Tuesday-equivalent observation per
  week, discard the extra. Preserves every validated figure and every frozen spec
  exactly, costs the entire benefit of the change, and needs a rule for which of the two
  observations is "the" weekly one (Wednesday's is the natural choice, being closest to
  the old Tuesday).
- **Make windows calendar-denominated.** Convert `window=52` into a time-based rolling
  window (`.rolling("364D")`). Correct, and it makes the pre-cutover and post-cutover
  series mean the same thing, but it changes every historical index value by a little
  (a 364-day window is not identical to 52 rows once holidays shift dates), which
  invalidates the cached per-instrument parquet and every figure computed from it.
- **Dual cadence, explicit.** Carry both and let each consumer choose. Most honest, most
  work, and it doubles the surface every study has to reason about.

**Recommendation: resample to weekly first, as a deliberate no-op cutover, then treat
"use the second observation" as a separate, pre-registered research question.** That
sequencing keeps the deployed book's behaviour unchanged across the cutover (so a change
in its P&L is still attributable to the market and not to the plumbing), and it puts the
interesting question (does a 2-day lag beat a 3-day lag, does twice-weekly sampling
improve the fade) where it belongs, behind a gate, instead of arriving as an uncontrolled
side effect of a CFTC scheduling decision.

## 3. Breaks outright

| where | what |
|---|---|
| `cotdata/src/cotdata/vintage_schedule.py:211` | `report_date_for_release` walks back to `weekday() != 1`, hardcoded Tuesday. Given a Wednesday release it returns the WRONG report date (the prior Tuesday), silently. This is the single most dangerous line in the stack, because it corrupts point-in-time provenance rather than raising. |
| `cotdata/src/cotdata/vintage_schedule.py:52` | `derive_release_date` is `report_date + 3`, weekend-pushed. Becomes `+2`, and the anchor is no longer a single weekday. |
| `cotdata/src/cotdata/vintage_schedule.py` (parse) | `parse_release_schedule` reads one release date per table cell and derives the report date from it. With two releases a week the CFTC page layout may change shape; the parser already raises rather than returning empty, which is the right failure. |

## 4. Silently wrong, which is worse

The release lag is hardcoded as 3 in at least eight places. Under semiweekly it is 2.

| where | form |
|---|---|
| `npf/src/npf/core/data_loader.py:33` | `df_oos.index + pd.Timedelta(days=3)`, comment says "Tuesday Report -> Friday Release" |
| `npf/src/npf/strategies/npf.py:60` | `release_lag_days` default `3`, threaded through lines 125 and 146 |
| `npf/src/npf/strategies/trend_donchian.py:42,75` | `release_lag_days: int = 3` |
| `npf/src/npf/validation/option1_filter.py:48` | `COT_RELEASE_LAG_DAYS = 3` |
| `npf/src/npf/validation/cmr_native_holdout.py:135` | `release_lag_days: int = 3` |
| `npf/src/npf/validation/cmr_algo_panel.py:152` | `tue + pd.Timedelta(days=3)`, variable literally named `tue` |
| `npf/src/npf/validation/news_failure_trigger.py:85` | `release_lag_days: int = 3` |
| `npf/src/npf/validation/correlation_failure_trigger.py:105` | `release_lag_days: int = 3` |

**The fix is not to change 3 to 2.** A backtest over pre-cutover data with lag 2 is
look-ahead: historically the data was not available until +3. The lag has to become a
**function of report date**, +3 before the cutover and +2 after, resolved from the vintage
release schedule rather than from a constant. cotdata already owns exactly that
(`resolve_release_date`, with `published` / `observed` / `announced` / `scheduled`
precedence), so the correct move is for npf to ask cotdata instead of adding 3 days.

Two further consequences inside npf:

- `npf/src/npf/strategies/npf.py:55-60` records that the oracle-lag study established
  `(3, None)` as the only arm a real-time reader can support, and that "every arm other
  than (3, None) uses information a real-time reader does not have". After the cutover
  the honest deployed convention is `(2, None)` post-cutover and `(3, None)` before. The
  study's conclusion is not wrong, its parameterisation is.
- `npf/src/npf/strategies/npf.py:215` documents `unwind_flags` informative bars as
  "Tuesday to Thursday on a regular calendar". With two snapshots a week there are fewer
  uninformative bars, so the interpolation-arm study's partition of the week changes.

## 5. The edge monitor will cry wolf

This one is sharp and easy to miss.

`crucible.validation.monitor.EdgeBaseline` freezes `trades_per_year`
(`crucible/src/crucible/validation/monitor.py:103,160`), and the CUSUM boundary is solved
from a false-alarm budget denominated in **calendar years**, converted into trades via
that frozen rate (`arl0_basis="years"`, line 246).

Doubling the sampling cadence roughly doubles a positioning book's firing rate. Against a
baseline frozen on weekly data that produces, with no change in the edge at all:

1. a firing-rate channel reading about 2x baseline (capped at SLIPPING by design, per
   `crucible/docs/edge_monitor.md`, so it cannot alone say DEGRADED, but it will not read
   HOLDING either), and
2. a **silently halved real ARL0 in calendar terms**: the same ARL0 in trades, arriving
   twice as fast. The false-alarm budget tightens by 2x without anything saying so.

`npf/scripts/orchestrate_trend.sh` has run with `--edge-decay` since 2026-08-02, and
`EdgeDecayTrigger` converts a verdict into a re-optimization trigger. Per the workspace
rules, every re-optimization adds variants to the `SearchSpaceLog` and inflates the
multiple-testing denominator of the verdict the trigger exists to refresh. So a CFTC
scheduling change can cascade into a spurious re-optimization that damages a real
verdict.

**Action: re-freeze the baseline at the cutover, deliberately, and treat the cutover as a
known structural break rather than letting the monitor discover it.** If the §2
recommendation (resample to weekly) is taken, this problem disappears, which is a further
argument for that sequencing.

## 6. Operational, and mostly cheap

**The producer wrappers need no code change.** `run-cot.cmd --poll` guards on the store's
`newest_data` fingerprint against the last confirmed delivery, not on a day of week, so
it is already cadence-agnostic. `cotdata-cot --cot-all` is idempotent. Verified by reading
`/Volumes/code/cotdata/scheduler/run-cot.cmd`.

What does need doing, all on the box:

1. **Add a Wednesday release poller**, a second task with the same shape as
   `cotdata COT (Fri release)`: Wed 15:25, `schtasks /RI 2 /DU 0045:00`, calling
   `run-cot.cmd --poll`. Without it the Wednesday release is picked up by the 08:10
   catch-up the following morning, so the data arrives, roughly 17 hours late. Not a data
   loss, but it defeats the point of the change and would quietly make the Wednesday
   observation unusable for a Wednesday decision.
2. **Add the new task to `verify-scheduling.ps1`.** Its expected-task table is keyed by
   task name (line 36), so a task that is not in the table is simply not verified. A
   poller with no repetition is a FAIL there, which is the behaviour you want.
3. The shared `last-delivered.txt` STATEFILE is safe for two pollers: each release moves
   the fingerprint, so Friday's poller sees `CURRENT != LAST` once Friday's data lands.
   No change needed, but worth stating because it looks like a race and is not.
4. `cotdata/src/cotdata/vintage.py:376` sets `BLIND_AFTER_DAYS = 9` as "one full weekly
   cycle plus two days of slack". The regeneration cycle shortens, so 9 days becomes
   looser than intended (three missed regenerations instead of two). Not broken, just
   less sensitive. Low priority.
5. `cotdata/src/cotdata/vintage.py:340` `EXPECT_WEEKLY = "weekly"` is documented as "new
   content every Friday". A naming and docs fix, not a logic one.
6. `cotdata/src/cotdata/vintage_cli.py:343-351` prints intervals that are not 7 days as "a
   real finding about the series". After the cutover that is every interval, so the
   finding becomes noise and the check needs to learn the cadence change.
7. `cot-analyzer/src/weekly_email_trigger.py` keys on "a COT week is a date", so it fires
   once per new report date and would send **twice a week**. That is arguably correct, but
   it is a policy decision (and the subject line says "Weekly"), so decide it rather than
   discover it.

**No change needed:** `cotdata/src/cotdata/store.py` writes whole-table parquet per
symbol with no weekly keying, so the store layer is cadence-agnostic.
`cotdata/src/cotdata/providers/cftc.py:99` guards future dates at `+7` days, which still
holds.

## 7. Governance: frozen specs that stop being true

Per `npf/AGENTS.md`, drift from a frozen spec is a finding to surface, not a detail to
reconcile. Two to surface:

- `npf/docs/trend_following/trend_following_cot.md:106` states "The COT frame is weekly,
  so those spans are [weeks]" for the 12/26/9 MACD, and line 173 pins point-in-time to the
  released report. The spec's stated premise expires at the cutover. The MACD spans are
  the clearest case: 12/26/9 over semiweekly reports is a six-week signal wearing a
  twelve-week name.
- `livebook/docs/PREREGISTRATION.md` and the deployed book: `livebook/livebook/divergence.py:27`
  and `livebook/bin/databento_divergence_check.py:321` both state the COT gates are weekly
  and unaffected by the divergence work. That stays true in kind but the gate now updates
  twice a week.

Separately, and this is the uncomfortable one: **every validated verdict in the stack was
established on weekly cadence.** The NPF deployment, the trend book's gate pass, the
crowdmon nulls. None of them are invalidated by the cutover (the past data is unchanged),
but none of them carries evidence about the semiweekly regime either. If the §2
recommendation is taken, that gap stays closed by construction, because the deployed book
keeps seeing a weekly series.

## 8. Suggested sequencing

Nothing here is urgent until CFTC names a date, and the first two items are worth doing
regardless because they are latent bugs today.

1. **cotdata, cadence-aware release schedule.** Replace the hardcoded Tuesday in
   `report_date_for_release` and the `+3` in `derive_release_date` with something that
   takes the cadence regime from a dated rule. This is the foundation: everything
   downstream should ask cotdata for the release date.
2. **npf, stop hardcoding 3.** Route all eight sites through cotdata's resolved release
   date. Pure refactor, no behaviour change on historical data, independently testable.
3. **Decide §2** (resample versus calendar windows versus dual). This is the judgment
   call and wants a written decision, probably an ADR in cotmetrics, since that is where
   the row-counted windows live.
4. **Producer: Wednesday poller plus verify-scheduling entry.** Cheap, and must be in
   place before the first Wednesday release.
5. **Re-freeze the edge-decay baseline at the cutover**, or confirm §2's resample makes it
   moot.
6. **Amend the frozen specs** with a dated note recording that the premise changed, rather
   than editing the premise.

## 9. Bottom line, in plain language

The plumbing is the easy part and most of it already copes. The producer wrappers need no
code change at all, the store does not care, and the handful of places that hardcode
"Tuesday" or "plus 3 days" are a day's careful work to route through the schedule logic
cotdata already owns.

The real problem is quieter. Every positioning index in this stack counts its lookback in
rows and calls the result "52 weeks". The moment CFTC publishes twice a week, those
windows become six-month windows wearing one-year labels, and for a year afterwards they
span both regimes at once. Nothing will error. The dashboard will render, the book will
trade, the tests will pass, and every index will mean something different from what it
meant the week before. On top of that the promoted book's edge monitor, which has a firing
rate frozen into it from weekly data, will see its trade count roughly double and can read
that as the book changing behaviour, which under the current wiring can trigger a
re-optimization that inflates the multiple-testing denominator of a verdict that was
perfectly fine.

My recommendation is to make the cutover a deliberate no-op: resample to one observation
per week at the read seam so the deployed book sees exactly the series it was validated
on, then ask "is the second observation worth anything?" as its own pre-registered
question behind the gate. That turns an uncontrolled change in the data into a controlled
experiment, which is the whole point of the architecture.

Confidence: **high** on the mechanics (every claim above is a file and line I read today).
**Unverified**: the cutover date, which reports are affected, and the file layout, all of
which need CFTC to say more. No code was changed and nothing was run.

---

## AMENDMENT 2026-12-14: the date is known, and it is Wednesday 2026-12-16

Supersedes §1 ("treat the date as unknown") and closes §1.1 question 1. Source: the CFTC
release-schedule page, read 2026-12-14. Everything below §1 in the original still stands.

**Published 2026 schedule, weekdays resolved:** Dec 04 Fri, 11 Fri, **16 Wed**, 18 Fri,
23 Wed, 30 Wed. Dec 04 and Dec 11 are the last two weekly Friday releases. **The cutover is
the Wednesday 2026-12-16 release**, two days after this amendment was written.

2027 runs Wed/Fri throughout (Jan 06, 08, 13, 15, 20, 22, 27, 29; Feb and Mar the same
shape), so the cadence is confirmed well past the cutover and is not a trial.

### What the schedule reveals that the press release did not

1. **Both bases are in scope.** The page states the Futures Only AND Futures and Options
   Combined reports both move. So all seven stored series are affected, not an ag subset.
   `cot_*_combined/` needs identical treatment to `cot_*/`.
2. **Two releases a week is not invariant.** Christmas (Fri Dec 25) and New Year (Fri Jan 1)
   are **dropped entirely**, not delayed: Dec 23 and Dec 30 each stand alone, so those two
   weeks carry ONE release. Separately, Jan 04 is a Monday carrying an asterisk, the
   existing delayed-release marker. **Code must not assume exactly two rows per week.**
   A cadence check that asserts "2 per week" will fire on Christmas week.
3. **Latency is 2 days on both anchors.** Wed release carries the prior Monday, Fri release
   carries the prior Wednesday.

### Measured: `report_date_for_release` is wrong from 2026-12-16 onward

Run against the real published schedule on 2026-12-14. The function is CORRECT for Dec 04
and Dec 11 (the remaining weekly releases) and wrong for every release after them:

| release | function returns | CFTC says | |
|---|---|---|---|
| 2026-12-11 Fri | 2026-12-08 Tue | 2026-12-08 | correct, pre-cutover |
| 2026-12-16 Wed | 2026-12-08 Tue | 2026-12-14 Mon | wrong by 6 days |
| 2026-12-18 Fri | 2026-12-15 Tue | 2026-12-16 Wed | wrong by 1 day |
| 2026-12-23 Wed | 2026-12-15 Tue | 2026-12-21 Mon | wrong by 6 days |
| 2026-12-30 Wed | 2026-12-22 Tue | 2026-12-28 Mon | wrong by 6 days |

**It is worse than wrong dates: it produces COLLISIONS.** Dec 11 and Dec 16 both return
2026-12-08. Dec 18 and Dec 23 both return 2026-12-15. Jan 04 and Jan 06 both return
2026-12-29. Two distinct releases claim one report_date, so `parse_release_schedule` writes
duplicate keys into `release_schedule.parquet` and the later row wins. Point-in-time
provenance silently resolves to the wrong release for roughly half of all rows after the
cutover. This is the one thing here that corrupts stored state rather than merely
mislabelling a window.

### Revised priority, two days out

The lookback problem in §2 is still the deepest, but it degrades gradually. These two are
sharp and dated.

1. **Before Wed 2026-12-16 15:30 ET: add the Wednesday poller** (§6 item 1) and its
   `verify-scheduling.ps1` entry (§6 item 2). Without it the Wednesday release is not
   collected until the Thursday 08:10 catch-up. That is a delay, not a loss (the catch-up
   is unconditional and `--cot-all` is idempotent), but livebook's 07:30 weekday job runs
   BEFORE the catch-up, so Thursday's livebook run would read a stale store.
2. **Before the vintage task next parses the schedule page: fix or disable
   `report_date_for_release`.** Refusing to parse is strictly better than writing colliding
   rows, and the parser already raises rather than returning empty, which is the right
   failure mode. A one-line guard that raises on a non-Friday release date would stop the
   corruption without needing the full cadence-aware rewrite.
3. **Decide §2 (resample versus calendar windows) now rather than after the fact.** The
   first semiweekly row enters every 52-row window on Dec 16. Each week of delay is a week
   of windows that are part weekly and part semiweekly, and the cache has to be rebuilt
   either way once the decision lands.

### Still unverified

The store's newest report date on 2026-12-14 is 2026-12-08 (Tuesday) across all four
reports, confirming nothing has cut over yet. The first Monday-dated row is the test.
Whether CFTC backfills or restates anything at the cutover is unknown.

---

## AMENDMENT 2, 2026-12-14: rehearsal, two corrections, and the readiness plan

### Corrections to amendment 1

1. **The release-schedule collision is not imminent.** The daily vintage task runs only
   `cotdata-vintage fetch` and `ingest --pending` (read from `run-vintage.cmd`); it does not
   parse the schedule page. The stored `release_schedule.parquet` was seeded once, on
   2026-08-02, from the old weekly page. The collisions in amendment 1 are real but fire
   only on a MANUAL re-seed, which is exactly what one would do in January to load the 2027
   page. Standing rule until `report_date_for_release` is fixed: **do not re-seed the
   schedule.** Post-cutover rows resolve through `published` (read from the static's own
   date field, so cadence-proof) or fall to `derived` (+3, one day late, conservative). The
   seeded `scheduled` rows for 2026-12-15 and 2026-12-22 are orphans: no report will carry
   those dates.
2. **The Wednesday poller is not the deadline item, and adding it first makes things
   worse.** Nothing downstream is ready to consume a Monday-dated row. With no poller the
   row reaches the Mac and the VPS at the Thursday 08:10 catch-up. With a poller it reaches
   them Wednesday 15:30. The poller pulls the deadline forward and buys nothing until a
   consumer wants the second observation. Add it after the gate below, not before.

### Rehearsal (measured)

Reproducer: `npf/scripts/cot_semiweekly_rehearsal.py <workdir>` (untracked in npf at the
time of writing). Data: live cotdata store, newest report 2026-12-08, live marketdata store
as of 2026-12-14, real `params.yaml`. Deterministic, no seed.

Design: two scratch copies of the store holding IDENTICAL positioning information. In one,
each of the last four Tuesday rows is replaced by a Monday row and a Wednesday row carrying
that Tuesday's values. Only the cadence differs. `npf.deploy.weekly_setups` is run on each.

| | weekly (base) | four weeks of semiweekly |
|---|---|---|
| exit code | 0 | 0 |
| CS setups | 9 | 10 (YM added) |
| C-only | 3 | 2 |
| newest-row index cells moved more than 0.5 pt | | 453 of 2056 |
| moved more than 10 pt | | 147 (max 68.0) |
| instruments with any index moved more than 10 pt | | 24 of 42 |

YM's commercial NPF index reads 59 on the weekly store and 92 on the semiweekly one, from
the same positions, which is what trips the extra setup. **Nothing crashes. The job exits
0 and writes a different list.** That is §2 of the original, now with a number on it, and
it shows up within four weeks, not gradually over a year.

Second measured artifact: prices. `CotIndexer` resamples bars to `W-TUE` and joins
backward, so a Monday-dated row receives the close of the PREVIOUS Tuesday's bar (six days
stale, and identical to the prior row's price), and a Wednesday-dated row receives
Tuesday's close (one day stale). No look-ahead in either case.

Third fact, about history: since 2004 the three futures-only reports hold 60,037 Tuesday
rows, 702 Monday rows and 50 Wednesday rows (holiday shifts), and **zero ISO weeks with
more than one report**. So a filter keyed on weekday alone would delete 702 legitimate
historical rows. Any gate has to be dated from the cutover.

### The readiness plan

Goal: the deployed book and the dash see one observation per week across the cutover, so
nothing changes meaning silently. The raw store keeps everything.

1. **Gate at `cotdata.get_cot`, default weekly.** All seven consumer call sites go through it
   (four in cotmetrics, three in npf; an earlier count of ten included docstring mentions), and its docstring already promises "weekly COT
   history", so default-weekly keeps the documented contract and semiweekly becomes the
   explicit opt-in (for example `cadence="all"`). Rule: for report dates on or after
   2026-12-14, drop Monday-dated rows, keeping the Friday-released Wednesday snapshot.
   Dated, because of the 702 historical Mondays. Not "latest row per week", because that
   would show the Monday row from Wednesday to Friday and then replace it, and a restated
   value is what livebook treats as an anomaly.
2. **Deadline: before the Thursday 2026-12-17 08:10 catch-up**, on every host that reads
   (the Mac checkouts are editable installs so a merge to main is the deploy; the VPS needs
   its cotdata checkout pulled).
3. **Acceptance test: rerun the rehearsal.** With the gate in, the semiweekly scratch store
   must produce the base setup list.
4. Then, in any order and without a date: the Wednesday poller plus its
   `verify-scheduling.ps1` entry, the `report_date_for_release` fix (before the 2027
   schedule is seeded), release lag as a function of report date, and the pre-registered
   question of whether the second observation is worth anything.

### Known and accepted on the gated path

- The kept snapshot is Wednesday, not Tuesday, and its joined price is Tuesday's close.
- `release_lag_days=3` on a Wednesday snapshot lands on Saturday, so the daily frames see
  it from Monday's bar where they used to see Tuesday's snapshot from Friday's bar. One
  session slower than before, never earlier, so no look-ahead. Expected from the default,
  not yet traced through livebook.
- The cutover week has an 8-day gap (Tue 12-08 to Wed 12-16).

### Open

- Holiday weeks. The schedule shows single Wednesday releases on Dec 23 and Dec 30 (Monday
  snapshots) and nothing on Dec 25. Whether the Wednesday Dec 23 snapshot is ever published
  is unknown. If it is not, the gate leaves that week empty, which `flows.py` already
  treats as a missed report week. Decide whether an empty week or a Monday stand-in is
  preferred before Dec 23.
- If a Monday holiday moves a snapshot to Tuesday, the weekday rule keeps both rows that
  week. Not observed yet.

---

## AMENDMENT 3, 2026-12-14: the weekly gate is built and passes its acceptance test

Step 1 of the readiness plan in amendment 2. Decision record:
[ADR-0004](../adr/ADR-0004-the-default-read-stays-weekly.md) (accepted 2026-12-14).

**What was built.** `get_cot(..., cadence="weekly" | "all")`, keyword-only, default
`"weekly"`. `cot.weekly_view` leaves out Monday-dated rows from `cot.SEMIWEEKLY_FROM`
(2026-12-14) on. Applied to each listing as it is read, before stitching and summing. The
store, the producer and `status.json` are untouched. `tests/test_cot_cadence.py` pins the
rule (20 tests: all seven series, the stitched, summed and single-listing paths, historical
Mondays left alone, no row ever withdrawn). Suite 293 passed, `ruff check src tests scripts`
clean on ruff 0.15.22.

**Acceptance test.** The back-dated rehearsal of amendment 2 cannot exercise a gate dated
2026-12-14, because its rewritten rows sit in November. So the script gained a second
design: `--design forward` replays the last four Tuesday rows as four future weeks from the
cutover on, Wednesday rows in the base store and Monday plus Wednesday rows (same values) in
the semiweekly store. Reproducer, from `npf/`:

    .venv/bin/python scripts/cot_semiweekly_rehearsal.py WORK --design forward
    .venv/bin/python scripts/cot_semiweekly_rehearsal.py WORK --design forward --cotdata-src PATH/src

| run | cotdata imported | cells moved more than 0.5 pt | more than 10 pt | index dumps identical |
|---|---|---|---|---|
| control | main checkout, no gate | 472 of 2056 | 141 (max 61.0) | no |
| acceptance | gate worktree | **0** | **0** | **yes** |

Both runs exit 0 and each prints the `cotdata.__file__` it imported, so the acceptance run
is known to have read the gated code and not the editable install. In this forward design
the setup LIST happened to match even without the gate (9 CS, 3 C-only in every run); the
index values are what discriminate.

**Not covered.** livebook's daily job and the dash were not run; they read through the same
function. The rehearsal's Monday and Wednesday rows are synthetic copies, not CFTC files, so
the first real Monday-dated file (Thursday 2026-12-17 08:10 on the Mac) is the real test.

**Residual, in cotmetrics, not fixed here.** `cotDatabase.latest_update_timestamp` reads
`status.json`'s raw `newest_data`, which will move to the Monday date. Expect on Thursday: a
cheap index rebuild that changes nothing, a navbar badge naming 2026-12-14 over pages whose
newest row is 2026-12-08, and, where `COT_WEEKLY_EMAIL` is on, one email repeating last
Friday's matrix.
