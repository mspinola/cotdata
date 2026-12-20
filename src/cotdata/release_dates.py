"""When was a COT report released? One answer per report date, with its provenance.

    from cotdata.release_dates import release_date, release_dates
    release_date("2023-01-31")      # Release(release_date=2023-02-24, source="announced", ...)
    release_dates(get_cot("GC").index)                    # a frame, one row per report date

The report date (the as-of) is when positions were measured. Nobody could read them until
the release, normally three days later and sometimes weeks. This module answers for the
whole history and never without saying how it knows. Needs no store: the history ships
with the package. Where a store is configured, its ``vintage/release_schedule.parquet``
rows are consulted first, so nothing a store already says changes.

Sources, best first. The first four are the existing levels of
``vintage_schedule.PRECEDENCE``, unchanged; the rest are added here.

=========== ==========================================================================
published   the weekly file's HTTP Last-Modified (store table, captured weeks only)
observed    first sighting by a live capture (stamped on stored observations only;
            this lookup never returns it)
announced   a date the CFTC stated for this report: the store's republication tables,
            plus the packaged ``release_announcements.csv`` (2008 to 2025)
scheduled   the CFTC's current release calendar (store table)
archived    the CFTC's release calendar for that year, read from an Internet Archive
            capture (``release_history.csv``, 1997-04 to 2007 and 2010 to 2025). The
            same kind of fact as ``scheduled``, a schedule the CFTC published, kept
            apart because the page is a capture and the report date is matched to it
inferred    worked out from a CFTC statement that fixes the procedure but does not
            list this date (the 2019 backlog, the early-1997 biweekly releases)
rule        the third federal business day after the report date, never before that
            week's Friday. Not a record. It gives the calendar's date on 1,208 of the
            1,213 stored report dates the archived calendars cover
bound       the latest date the release can have been; the exact day is not known
            (biweekly reports before 1997, four reports of the 2013 shutdown)
derived     report date + 3 days, holiday-naive. Never returned by this lookup; it is
            what ``cotdata-schedule backfill`` stamps on stored observations
unknown     no release date is given: before 1992-10-06, and from 2026-12-14 (two
            reports a week) unless the store's table has the report
=========== ==========================================================================

``DOCUMENTED`` is the set to keep for strict point-in-time work: the levels where the
date comes from a CFTC record. Excluding only ``derived`` is not enough on this lookup,
because ``rule``, ``inferred`` and ``bound`` are not records either.

Everything here is a lower bound on when a reader had the numbers: the release is 15:30
Eastern, after most futures settle, and before the web the channel was the mail.

Measurements and sources: docs/analysis/2026-12-20-release-date-history.md.
"""
from __future__ import annotations

import bisect
import csv
import datetime as dt
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

import pandas as pd

from .cot import SEMIWEEKLY_FROM

SOURCES = ("published", "observed", "announced", "scheduled", "archived", "inferred",
           "rule", "bound", "derived", "unknown")
DOCUMENTED = frozenset({"published", "observed", "announced", "scheduled", "archived"})

# The first weekly (Tuesday) report. Before it reports were mid-month and month-end, and
# the CFTC's own accounts of when those were published conflict, so no date is given.
WEEKLY_REPORTS_FROM = dt.date(1992, 10, 6)
# Reports from this date were released the Friday after (first weekly release 2000-10-13).
# Before it the futures-only report came out every other Friday carrying two Tuesdays.
WEEKLY_RELEASES_FROM = dt.date(2000, 10, 10)
# First biweekly release on the documented 14-day phase. Not listed by the CFTC: its page
# of 1997-01-20 puts the combined report on Tuesday 1997-01-21 "due to the holiday", and
# the combined report followed the futures-only Friday by one business day.
_PHASE_FROM = dt.date(1997, 1, 17)
_SEMIWEEKLY_FROM = SEMIWEEKLY_FROM.date()

# Weekdays on which federal offices in Washington were closed without being a scheduled
# holiday. Each one moved a release, shown by the CFTC calendar or announcement named.
UNSCHEDULED_CLOSURES = {
    dt.date(2003, 12, 26): "executive order (calendar: 2003-12-29)",
    dt.date(2004, 6, 11): "National Day of Mourning, President Reagan (calendar: 2004-06-14)",
    dt.date(2007, 1, 2): "National Day of Mourning, President Ford (calendar: 2007-01-08)",
    dt.date(2008, 12, 26): "executive order (CFTC announcement 2008-12-29)",
    dt.date(2014, 12, 26): "executive order (CFTC announcement 2014-12-19)",
    dt.date(2018, 12, 5): "National Day of Mourning, President G. H. W. Bush "
                          "(CFTC announcement 2018-12-04)",
    dt.date(2020, 12, 24): "executive order (CFTC announcement 2020-12-28)",
    dt.date(2025, 1, 9): "National Day of Mourning, President Carter "
                         "(CFTC announcement 2025-01-07)",
}

_PRE_WEEKLY_NOTE = (
    "before the first weekly report (1992-10-06): reports were mid-month and month-end, "
    "and the CFTC's accounts of when they were published conflict (71 FR 35627 against "
    "its 1997 historical-files note), so no date is given")


_SEMIWEEKLY_NOTE = (
    "from 2026-12-14 the CFTC publishes two reports a week and no rule here is checked "
    "against that cadence; a store's release table (cotdata-schedule sync / published) "
    "is the only source")


@dataclass(frozen=True)
class Release:
    """One report's release date and how it is known."""
    report_date: dt.date
    release_date: dt.date | None
    source: str
    note: str

    @property
    def documented(self) -> bool:
        return self.source in DOCUMENTED


# ── US federal holidays, as observed ────────────────────────────────────────
def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    d = dt.date(year, month, 1)
    return d + dt.timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))


def _last_monday(year: int, month: int) -> dt.date:
    d = dt.date(year, month + 1, 1) - dt.timedelta(days=1)
    return d - dt.timedelta(days=d.weekday())


def _observed(d: dt.date) -> dt.date:
    if d.weekday() == 5:
        return d - dt.timedelta(days=1)
    if d.weekday() == 6:
        return d + dt.timedelta(days=1)
    return d


@lru_cache(maxsize=None)
def federal_holidays(year: int) -> frozenset:
    """Federal holidays observed in ``year`` (1986 on), including a New Year's Day of the
    following year observed on December 31. Computed here rather than taken from pandas
    so the answer cannot move with the installed pandas version."""
    days = {
        _observed(dt.date(year, 1, 1)),
        _nth_weekday(year, 1, 0, 3),            # Martin Luther King Jr.
        _nth_weekday(year, 2, 0, 3),            # Washington's Birthday
        _last_monday(year, 5),                  # Memorial Day
        _observed(dt.date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),            # Labor Day
        _nth_weekday(year, 10, 0, 2),           # Columbus Day
        _observed(dt.date(year, 11, 11)),       # Veterans Day
        _nth_weekday(year, 11, 3, 4),           # Thanksgiving
        _observed(dt.date(year, 12, 25)),
        _observed(dt.date(year + 1, 1, 1)),
    }
    if year >= 2021:
        days.add(_observed(dt.date(year, 6, 19)))  # Juneteenth
    return frozenset(d for d in days if d.year == year)


def is_business_day(d: dt.date) -> bool:
    return (d.weekday() < 5 and d not in federal_holidays(d.year)
            and d not in UNSCHEDULED_CLOSURES)


def rule_release_date(report_date) -> dt.date:
    """The rule: the third federal business day after the report date, and never before
    the Friday of that week.

    The first half is the CFTC's own wording (71 FR 35627: publication moved "to the third
    business day after the 'as of' date in 1992"). For a Tuesday report it is Friday, or
    Monday when a holiday falls on Wednesday to Friday. For the Monday report of a
    Tuesday-holiday week it is still Friday, which is where "Friday, pushed past any
    holiday in the week" goes wrong (it says Monday). The second half covers a
    Monday-dated report in a week with no holiday, which the calendars put on Friday."""
    rd = _as_date(report_date)
    d, left = rd, 3
    while left:
        d += dt.timedelta(days=1)
        left -= is_business_day(d)
    friday = rd + dt.timedelta(days=2)
    friday += dt.timedelta(days=(4 - friday.weekday()) % 7)
    return max(d, friday)


# ── Packaged history ────────────────────────────────────────────────────────
def _as_date(x) -> dt.date:
    return pd.Timestamp(x).date()


def _read_packaged(name: str) -> list[dict]:
    with resources.files("cotdata").joinpath(name).open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@lru_cache(maxsize=None)
def archived_calendar() -> tuple:
    """``(release_dates, rows)``: every futures-only release date the CFTC's archived
    calendars list, ascending, and the full rows (marker, capture timestamp, url)."""
    rows = _read_packaged("release_history.csv")
    return tuple(dt.date.fromisoformat(r["release_date"]) for r in rows), tuple(rows)


@lru_cache(maxsize=None)
def _announcements() -> dict:
    return {dt.date.fromisoformat(r["report_date"]):
            (dt.date.fromisoformat(r["release_date"]), r["source"], r["note"])
            for r in _read_packaged("release_announcements.csv")}


def _roll(d: dt.date) -> dt.date:
    while not is_business_day(d):
        d += dt.timedelta(days=1)
    return d


@lru_cache(maxsize=None)
def _biweekly_lists() -> tuple:
    """Release dates of the biweekly era under the two possible pairings.

    From 1997-01-17 both are the same: phase Fridays to 1997-03-28, then the CFTC's
    listed dates. Before it nothing fixes which Tuesdays were paired, so one list runs
    the documented phase back unbroken and the other takes the opposite Fridays."""
    listed = [d for d in archived_calendar()[0] if d < dt.date(2000, 10, 13)]
    bridge, d = [], _PHASE_FROM
    while d < listed[0]:
        bridge.append(_roll(d))
        d += dt.timedelta(days=14)
    out = []
    for first in (dt.date(1992, 10, 16), dt.date(1992, 10, 9)):
        early, d = [], first
        while d <= _PHASE_FROM - dt.timedelta(days=8):
            early.append(_roll(d))
            d += dt.timedelta(days=14)
        out.append(tuple(early + bridge + listed))
    return out[0], out[1], frozenset(bridge)


def _first_on_or_after(dates, d: dt.date):
    i = bisect.bisect_left(dates, d)
    return dates[i] if i < len(dates) else None


def _capture_note(release: dt.date) -> str:
    dates, rows = archived_calendar()
    row = rows[bisect.bisect_left(dates, release)]
    mark = {"*": ", marked as delayed by a federal holiday",
            "**": ", marked as using Monday data for a Tuesday holiday"}.get(row["marker"], "")
    return f"CFTC release calendar, Internet Archive capture {row['capture']}{mark}"


# ── Resolution ──────────────────────────────────────────────────────────────
def _biweekly(rd: dt.date) -> Release:
    same, opposite, bridge = _biweekly_lists()
    floor = rd + dt.timedelta(days=3)
    a, b = _first_on_or_after(same, floor), _first_on_or_after(opposite, floor)
    if a == b:
        if a in bridge:
            return Release(rd, a, "inferred",
                           "biweekly release on the documented 14-day phase; the CFTC's "
                           "listed dates start 1997-04-11, and its page of 1997-01-20 "
                           "places a release on 1997-01-17")
        return Release(rd, a, "archived",
                       _capture_note(a) + "; released every other Friday, each release "
                       "carrying the two previous Tuesdays")
    return Release(rd, max(a, b), "bound",
                   f"biweekly release, pairing not documented before 1997: released "
                   f"{min(a, b).isoformat()} or {max(a, b).isoformat()}, the later is given")


def _weekly(rd: dt.date) -> Release:
    rule = rule_release_date(rd)
    cal = _first_on_or_after(archived_calendar()[0], rd + dt.timedelta(days=3))
    if cal is None or (cal - rd).days > 10:
        return Release(rd, rule, "rule",
                       "third federal business day after the report date (never before "
                       "that week's Friday); no CFTC calendar or announcement covers "
                       "this report")
    closed = [c for c in UNSCHEDULED_CLOSURES if rd < c <= cal]
    if closed and rule > cal:
        c = closed[0]
        return Release(rd, rule, "rule",
                       f"third federal business day after the report date; the archived "
                       f"calendar lists {cal.isoformat()}, but federal offices were closed "
                       f"on {c.isoformat()}: {UNSCHEDULED_CLOSURES[c]}")
    return Release(rd, cal, "archived", _capture_note(cal))


def _packaged(rd: dt.date) -> Release:
    hit = _announcements().get(rd)
    if hit:
        return Release(rd, *hit)
    if rd < WEEKLY_REPORTS_FROM:
        return Release(rd, None, "unknown", _PRE_WEEKLY_NOTE)
    if rd >= _SEMIWEEKLY_FROM:
        return Release(rd, None, "unknown", _SEMIWEEKLY_NOTE)
    if rd < WEEKLY_RELEASES_FROM:
        return _biweekly(rd)
    return _weekly(rd)


def _store_schedule() -> pd.DataFrame | None:
    """The configured store's release table, or None when there is no store to read."""
    from . import vintage_schedule
    try:
        return vintage_schedule.read_release_schedule()
    except RuntimeError:            # COTDATA_STORE unset: the packaged history answers
        return None


def _store_map(schedule) -> dict:
    from . import vintage_schedule
    if schedule is None:
        schedule = _store_schedule()
    if schedule is None or schedule is False or len(schedule) == 0:
        return {}
    notes = {}
    for _, r in schedule.iterrows():
        notes[(pd.Timestamp(r["report_date"]).normalize(), r.get("source"))] = r.get("note")
    out = {}
    for rd, (rel, src) in vintage_schedule._schedule_map(schedule).items():
        note = notes.get((rd, src))
        out[rd.date()] = (rel, src, "" if note is None or pd.isna(note) else str(note))
    return out


def release_date(report_date, *, schedule=None) -> Release:
    """The release date of the report dated ``report_date``, and how it is known.

    ``schedule``: a release-schedule frame to consult first (the columns of
    ``vintage_schedule.read_release_schedule``). ``None`` reads the configured store's
    table when ``COTDATA_STORE`` is set and uses the packaged history alone when it is
    not; ``False`` uses the packaged history alone.

    Any date gets an answer, whether or not a report carries it. ``release_date`` is
    ``None`` only for ``unknown``.
    """
    return _resolve(_as_date(report_date), _store_map(schedule))


def _resolve(rd: dt.date, store: dict) -> Release:
    hit = store.get(rd)
    if hit:
        return Release(rd, *hit)
    return _packaged(rd)


def release_dates(report_dates, *, schedule=None) -> pd.DataFrame:
    """``release_date`` for many report dates: a frame indexed by ``report_date`` with
    ``release_date`` (datetime64, NaT for ``unknown``), ``source`` and ``note``.
    Duplicates collapse; order is ascending."""
    store = _store_map(schedule)
    days = sorted({_as_date(d) for d in report_dates})
    rows = [_resolve(d, store) for d in days]
    return pd.DataFrame(
        {"release_date": pd.to_datetime([r.release_date for r in rows]),
         "source": [r.source for r in rows],
         "note": [r.note for r in rows]},
        index=pd.DatetimeIndex(days, name="report_date"))
