# When COT reports were released, 1992 to 2025: sources and measurements

**Date:** 2026-12-20. Point-in-time. Per the doc lifecycle, `analysis/` is never amended: a
later measurement that contradicts this goes in a new dated file.

**Reproducers:** `scripts/build_release_history.py` rebuilds `src/cotdata/release_history.csv`
from pinned Internet Archive captures (deterministic; a clean `git diff` after a rerun is the
check). `scripts/release_date_coverage.py` prints every count below, run against the live
store (`~/code/cotdata_store`, schema 2, newest report 2026-12-16, cotdata `51d922e` plus this
change). Dates only: nothing here reads a position or a price.

## Bottom line, in plain words

A COT report is dated the day positions were measured and is public some days later. Until now
cotdata could say when only from 2025-09-30 on (88 rows in a store's release table). Everything
earlier was "report date plus 3 days", which is right on a normal week and wrong on the weeks
that matter.

`cotdata.release_dates` now answers for every report date from 1992-10-06, and says how it
knows. Of the 1,950 distinct report dates in the store's Legacy history:

| source | report dates | what it is |
|---|---|---|
| `archived` | 1,356 | the CFTC's own release calendar for that year, from an Internet Archive capture |
| `bound` | 226 | the latest the release can have been (222 biweekly reports before 1997, 4 of the 2013 shutdown) |
| `unknown` | 162 | before 1992-10-06: no date given |
| `rule` | 103 | third business day; 2008, 2009 and two other reports |
| `announced` | 30 | a date the CFTC stated for that report |
| `scheduled` | 29 | the store's 2026 calendar rows |
| `published` | 23 | the store's HTTP Last-Modified rows |
| `inferred` | 21 | counted out from a stated procedure (12 in early 1997, 9 in the 2019 backlog) |

Without a store the last three become 153 `rule`, 30 `announced` and 2 more `unknown` (the
two reports dated after 2026-12-14).

**Report date plus 3 is early on 463 of the 1,788 dated reports.** 326 of them are in the
biweekly era, where every other report waited a further week (median 7 days). The other 137
are holiday weeks (3 days) and the four disruptions, up to 47 days.

Strength of each part: the 1997 to 2025 calendar and announcement dates are documented, the
rule is well checked (below), the 1992 to 1996 dates are honest brackets and not dates, and
before October 1992 nothing is claimed.

## 1. Sources

All are CFTC pages or CFTC press releases.

| # | source | gives |
|---|---|---|
| S1 | 71 FR 35627 (June 21, 2006) at 35629 | publication "to every two weeks in 1992, and to weekly in 2000"; "the third business day after the 'as of' date in 1992" |
| S2 | CFTC release calendars for 1997 to 2002, `www.cftc.gov/dea/calendar/deacalendarYY.htm`, Wayback captures of 2001 and 2003 | futures-only release dates 1997-04-11 to 2002-12-27. "The 'futures only' report is normally released biweekly on Friday ... The release includes data from the previous two Tuesdays." Weekly from 2000-10-13 |
| S3 | the same calendar at `deacalendarlatest.htm` (2003) and `www.cftc.gov/dea/deacotcalendar.htm` (2004 to 2007), nine captures | release dates 2002-12-20 to 2007-12-28, spelled out with weekday |
| S4 | `www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm`, 30 captures 2010-07 to 2025-08 (two a year) | release dates 2010-01-04 to 2025-12-29, with `*` (delayed by a holiday) and from 2023 `**` (Monday data, Tuesday holiday) |
| S5 | CFTC `dea/cot.html` as captured 1997-01-20 | "Due to the holiday on January 20, 1997, the futures and options COT report will be released on Tuesday, January 21, 1997". With S2's rule that the combined report follows the futures-only Friday, a futures-only release on 1997-01-17 (an inference) |
| S6 | CFTC Historical Special Announcements page (2008 on), as scraped into a store's `announcements.parquet` | the one-off dates in section 3 |
| S7 | CFTC press release 6745-13 (2013-10-23) | the 2013 shutdown backlog |
| S8 | CFTC press release 7864-19 (2019-01-29) | the 2018-19 shutdown backlog |

Every capture timestamp is pinned in `scripts/build_release_history.py` and carried per row in
`release_history.csv`.

**Not found:** calendars for 2008 and 2009 (the old address stopped answering during 2007 and
the new one was first captured in April 2010); any calendar, notice or release list for
1992-10 to 1997-01; anything dated for a specific report before October 1992.

## 2. The archived calendars

1,304 futures-only release dates, 1997-04-11 to 2025-12-29, every year but 2008 and 2009.
82 are not Fridays: 81 Mondays and one Tuesday (2014-12-30).

Two properties to know before trusting a row:

- **It is a schedule, and the CFTC edited it.** Where two captures list the same week the
  later capture wins. The 2003 page gained a Monday 2003-09-22 release, with no asterisk, after
  Hurricane Isabel closed federal offices on the Thursday and Friday.
- **It was not always edited.** A calendar captured before an unscheduled closure still shows
  the original date. Section 4 lists the three cases found.

A report date is matched to the first listed release on or after report date + 3 days. For the
weekly era that is also at most 10 days later, or the report falls to the rule. The match
handles the Monday-dated report of a Tuesday-holiday week and the delayed Monday release of an
ordinary week without a holiday calendar.

**Biweekly check.** The 92 dates from 1997-04-11 to 2000-10-06 sit on one 14-day phase with no
gap, five of them the Monday after a holiday Friday (1997-07-07, 1998-01-05, 1998-07-06,
1999-01-04, 2000-01-03). A separate hand transcription of the same pages, made for an earlier
private study, has the same 92 dates and the same five Mondays. 1998-01-02 was not a federal
holiday, so the CFTC also delayed for reasons a holiday calendar does not predict.

## 3. Dates the CFTC stated for one report

`src/cotdata/release_announcements.csv`, 43 rows, each with the announcement quoted in its
`note`. All 43 report dates exist in the store.

| reports | release | source | from |
|---|---|---|---|
| 2008-12-22, 2008-12-30 | 2008-12-29, 2009-01-05 | announced | S6, 2008-12-29 |
| 2013-10-01 | 2013-10-25 | announced | S7 |
| 2013-10-08 to 2013-10-29 (4) | no later than 2013-11-08 | bound | S7: "on a rolling basis", schedule resumed "by the November 8, 2013 release date" |
| 2014-07-01 | 2014-07-04 | announced | S6, 2014-07-07: scheduled for Monday, "inadvertently published on Friday" |
| 2014-12-23 | 2014-12-30 | announced | S6, 2014-12-19 |
| 2015-06-30 | 2015-07-06 | announced | S6, 2015-06-30 |
| 2018-12-24 | 2019-02-01 | announced | S8 |
| 2018-12-31 to 2019-02-26 (9) | 2019-02-05 to 2019-03-05 | inferred | S8: "one report on Tuesday and another on Friday of each week" |
| 2020-12-21 | 2020-12-28 | announced | S6, 2020-12-28 |
| 2021-06-15 | 2021-06-21 | announced | S6, 2021-06-17 (first Juneteenth) |
| 2023-01-31 to 2023-03-14 (7) | 2023-02-24 to 2023-03-21 | announced | S6, seven announcements (ION outage) |
| 2025-01-07 | 2025-01-13 | announced | S6, 2025-01-07 |
| 2025-09-30 to 2025-12-23 (13) | 2025-11-19 to 2025-12-29 | announced | S6, the 2025-12-09 table |

The 2019 sequence is counted out, not listed, so it is `inferred`. It closes: eleven reports
were pending, the eleventh slot is Friday 2019-03-08, and that is the normal release of the
2019-03-05 report on the 2019 calendar.

`docs/design/cot_vintage.md` section 10 refuses to machine-parse dates out of announcement
prose. These rows do not reopen that: each is a sentence that names one report and one date,
read by a person and quoted in the row. Where a date had to be worked out it is flagged
`inferred` or `bound` and never `announced`.

The 13 packaged 2025 rows are the same 13 a store's table holds, so the answer is the same
with or without a store.

## 4. The rule, and how well it does

`rule_release_date`: the third federal business day after the report date (S1's wording), and
never before the Friday of that week.

Of the 1,367 weekly-era report dates in the store (2000-10-10 to 2026-12-08), 1,213 are
covered by an archived calendar. **The rule gives the calendar's date on 1,208.** The five:

| report | calendar | rule | what happened |
|---|---|---|---|
| 2003-09-16 | 2003-09-22 | 2003-09-19 | Hurricane Isabel; the calendar is the record. Answer: `archived` |
| 2015-11-10 | 2015-11-13 | 2015-11-16 | calendar (captured 2015-12-28) lists Friday despite Veterans Day on Wednesday. Unexplained. Answer: `archived` |
| 2018-12-04 | 2018-12-07 | 2018-12-10 | offices closed Wednesday 12-05 (Day of Mourning); calendar captured in October. Answer: `rule` |
| 2021-06-15 | 2021-06-18 | 2021-06-21 | first Juneteenth, enacted the day before. CFTC announced Monday. Answer: `announced` |
| 2025-01-07 | 2025-01-10 | 2025-01-13 | offices closed Thursday 01-09. CFTC announced Monday. Answer: `announced` |

So on the two the CFTC later confirmed, the rule was right and the stale calendar wrong. That
is why a known unscheduled closure inside the window overrides the calendar (2018-12-04), and
why that list (`UNSCHEDULED_CLOSURES`, eight days) holds only closures a calendar or an
announcement corroborates.

The rule also reproduces all 64 rows of the store's own table that predate 2026-12-14,
including the six holiday-delayed weeks of the 2026 calendar.

**A simpler rule is wrong on Monday reports.** "The Friday of the report's week, moved to the
next business day when a holiday falls after the report date and on or before that Friday"
agrees with every Tuesday report. It disagrees with the calendar on 10 Monday-dated reports
(2002-12-23, 2006-07-03, 2007-12-24, 2012-12-24, 2012-12-31, 2017-07-03, 2018-12-24,
2018-12-31, 2023-07-03, 2025-11-10), saying Monday where the calendar says Friday. The CFTC's 2018-12-21 announcement says so directly: "the next two releases
of Commitment of Traders will use Monday data while the publication date will be Friday as
usual." Anything using that rule reads those reports three days late, which is safe for
point-in-time work and wrong as a record.

Federal holidays are computed in `release_dates.federal_holidays`, not taken from pandas,
whose calendar gained Juneteenth in one of its releases. It equals pandas' calendar on every
day from 1986 to 2030 under pandas 2.x.

## 5. The biweekly era before 1997

S1 and S2 fix the rule: every other Friday, two Tuesdays per release. Nothing found fixes
which Tuesdays were paired before 1997-01-17. So each report from 1992-10-06 to 1996-12-31 was
released on one of two dates a week apart (the documented phase run back unbroken, or the
opposite Fridays). `release_date` is the later of the two, the source is `bound`, and the
note names both. The earlier private study carried the two pairings as separate arms for the
same reason. 222 report dates.

The 12 reports from 1997-01-07 to 1997-03-25 are `inferred`: on the documented phase, which
S5 places at 1997-01-17, but before the first listed date.

Assumed and not separately sourced: that every pre-1997 release carried both Tuesdays, and
that a holiday Friday moved the release to the next federal business day.

## 6. Before October 1992

No date is given. Reports were mid-month and month-end. S1 says the mid-month reports were
published from 1990; the CFTC's 1997 historical-files note says "prior to September 30, 1992
only mid-month and month-end data are available. Since the mid-month data were not published
on a current basis, they may contain identifiable data errors." The month of the 1990 and 1992
changes is not documented and no release of a specific report was found. 162 report dates,
source `unknown`.

## 7. Limits

- Every date is a lower bound on when a reader had the numbers. The release is 15:30 Eastern,
  after most futures settle, and before web access (1995) the channel was the mail.
- `archived` dates are schedules. A disruption the CFTC neither rescheduled on the page nor
  announced is invisible here. The week of 2001-09-11 is the known suspect: the 2001 calendar
  was last updated in June and lists Friday 2001-09-14.
- From 2026-12-14 the CFTC publishes two reports a week. No rule is checked against that
  cadence, so without a store row the answer is `unknown`.
- Three Friday-dated report dates in the store (2001-12-21, 2001-12-28, 2003-02-14) and
  1997-12-19 are named by no source. They are matched to the next listed release like any
  other date.
