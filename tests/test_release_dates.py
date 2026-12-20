"""cotdata.release_dates: when a report was released, and how that is known.

The packaged history needs no store, so most of these run with COTDATA_STORE unset on
purpose: a reader with the package alone must get the same answers.
"""
import datetime as dt

import pandas as pd
import pytest

from cotdata import release_dates as R

D = dt.date


@pytest.fixture()
def no_store(monkeypatch):
    monkeypatch.delenv("COTDATA_STORE", raising=False)


@pytest.fixture()
def store_env(tmp_path, monkeypatch):
    monkeypatch.setenv("COTDATA_STORE", str(tmp_path))
    return tmp_path


def _rel(report_date, **kw):
    r = R.release_date(report_date, **kw)
    return r.release_date, r.source


# ── the packaged tables ─────────────────────────────────────────────────────
def test_archived_calendar_is_sorted_unique_weekdays():
    dates, rows = R.archived_calendar()
    assert len(dates) == len(rows) == 1304
    assert list(dates) == sorted(set(dates))
    assert all(d.weekday() < 5 for d in dates)
    assert dates[0] == D(1997, 4, 11) and dates[-1] == D(2025, 12, 29)
    # 2008 and 2009 were never captured; absent on purpose, not by a parse failure.
    assert {d.year for d in dates} == set(range(1997, 2026)) - {2008, 2009}
    assert {r["marker"] for r in rows} == {"", "*", "**"}


def test_biweekly_calendar_is_the_cftcs_92_dates_on_one_phase():
    """1997-04-11 to 2000-10-06: 92 futures-only releases, every one a phase Friday or the
    Monday after it. An independent transcription of the same CFTC pages (npf's biweekly
    release-lag study) counts the same 92 and the same five Monday delays."""
    dates = [d for d in R.archived_calendar()[0] if d <= D(2000, 10, 6)]
    assert len(dates) == 92
    mondays = [d for d in dates if d.weekday() == 0]
    assert mondays == [D(1997, 7, 7), D(1998, 1, 5), D(1998, 7, 6), D(1999, 1, 4), D(2000, 1, 3)]
    for d in dates:
        friday = d - dt.timedelta(days=(d.weekday() - 4) % 7)
        assert (friday - D(1997, 4, 11)).days % 14 == 0


def test_announcements_are_well_formed():
    ann = R._announcements()
    assert len(ann) == 43
    for report, (release, source, note) in ann.items():
        assert release > report
        assert source in ("announced", "inferred", "bound")
        assert "CFTC" in note


def test_sources_extend_the_existing_precedence_without_reordering_it():
    from cotdata import vintage_schedule as vs
    assert vs.PRECEDENCE == ("published", "observed", "announced", "scheduled",
                             "derived", "unknown")
    kept = [s for s in R.SOURCES if s in vs.PRECEDENCE]
    assert kept == list(vs.PRECEDENCE)
    assert R.DOCUMENTED == {"published", "observed", "announced", "scheduled", "archived"}
    # the store-side fallback is untouched: still +3 days, still holiday-naive
    assert vs.derive_release_date("2010-11-09") == D(2010, 11, 12)
    assert vs.resolve_release_date("2010-11-09") == (D(2010, 11, 12), "derived")


# ── federal holidays ────────────────────────────────────────────────────────
def test_federal_holidays_known_dates():
    assert D(2021, 12, 31) in R.federal_holidays(2021)      # New Year 2022, a Saturday
    assert D(2022, 1, 1) not in R.federal_holidays(2022)
    assert D(2021, 6, 18) in R.federal_holidays(2021)       # first Juneteenth, observed Friday
    assert D(2020, 6, 19) not in R.federal_holidays(2020)
    assert D(2026, 7, 3) in R.federal_holidays(2026)        # July 4 on a Saturday
    assert D(2023, 11, 23) in R.federal_holidays(2023)      # Thanksgiving
    assert D(2024, 5, 27) in R.federal_holidays(2024)       # Memorial Day
    assert len(R.federal_holidays(2019)) == 10 and len(R.federal_holidays(2023)) == 11


def test_federal_holidays_match_pandas_before_juneteenth():
    """pandas' calendar is the reference npf used. Compared only through 2020 because
    whether pandas knows Juneteenth depends on its version, which is the reason the
    holidays are computed here at all."""
    from pandas.tseries.holiday import USFederalHolidayCalendar
    theirs = {d.date() for d in USFederalHolidayCalendar().holidays("1986-01-01", "2020-12-31")}
    ours = set().union(*(R.federal_holidays(y) for y in range(1986, 2021)))
    assert ours == theirs


# ── the rule ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("report, release", [
    ("2009-03-10", D(2009, 3, 13)),     # plain week: Friday
    ("2008-11-25", D(2008, 12, 1)),     # Thanksgiving Thursday: Monday
    ("2009-06-30", D(2009, 7, 6)),      # July 4 observed Friday: Monday
    ("2026-11-10", D(2026, 11, 16)),    # Veterans Day Wednesday: Monday
    ("2012-12-24", D(2012, 12, 28)),    # Monday report, Tuesday holiday: still Friday
    ("2023-07-03", D(2023, 7, 7)),      # the same, July 4
    ("2004-04-12", D(2004, 4, 16)),     # Monday report, no holiday: Friday, not Thursday
    ("2007-01-03", D(2007, 1, 8)),      # Wednesday report: third business day is Monday
    ("2014-12-23", D(2014, 12, 30)),    # Thursday holiday + Friday closure: Tuesday
    ("2008-12-22", D(2008, 12, 29)),    # Monday report, Thursday holiday + Friday closure
])
def test_rule(report, release):
    assert R.rule_release_date(report) == release


def test_rule_reproduces_the_archived_calendar_on_tuesdays(no_store):
    """Every non-holiday Tuesday the calendars cover, outside announced weeks and weeks
    with an unscheduled closure. The rule gives the calendar's date on all but three, and
    each of the three has a reason that is not the rule's to know."""
    ann = R._announcements()
    cal = R.archived_calendar()[0]
    checked, differ = 0, {}
    for t in pd.date_range("2000-10-10", "2025-12-23", freq="W-TUE"):
        d = t.date()
        week = [d + dt.timedelta(days=i) for i in range(1, 7)]
        if (d.year in (2008, 2009) or d in ann or not R.is_business_day(d)
                or any(x in R.UNSCHEDULED_CLOSURES for x in week)):
            continue
        listed = R._first_on_or_after(cal, d + dt.timedelta(days=3))
        checked += 1
        if listed != R.rule_release_date(d):
            differ[d] = listed
    assert checked > 1100
    assert differ == {
        D(2002, 12, 24): D(2002, 12, 27),   # that week's report was dated Monday 12-23
        D(2003, 9, 16): D(2003, 9, 22),     # Hurricane Isabel closed offices Thu and Fri
        D(2015, 11, 10): D(2015, 11, 13),   # calendar lists Friday despite Veterans Day
    }


# ── a Monday-release holiday week ───────────────────────────────────────────
def test_holiday_week_released_monday_is_archived_not_a_rule(no_store):
    r = R.release_date("2010-11-09")                # Veterans Day Thursday 2010-11-11
    assert (r.release_date, r.source) == (D(2010, 11, 15), "archived")
    assert "delayed by a federal holiday" in r.note and "Internet Archive capture 2010" in r.note
    assert r.documented
    assert _rel("2010-11-16") == (D(2010, 11, 19), "archived")
    assert _rel("2010-11-23") == (D(2010, 11, 29), "archived")      # Thanksgiving


def test_monday_data_week_is_released_friday(no_store):
    """July 4 2023 was a Tuesday: the report is dated Monday and comes out Friday. The
    'Friday pushed past any holiday in the week' rule puts it on Monday 07-10."""
    r = R.release_date("2023-07-03")
    assert (r.release_date, r.source) == (D(2023, 7, 7), "archived")
    assert "Monday data" in r.note


def test_years_with_no_calendar_fall_to_the_rule(no_store):
    r = R.release_date("2008-11-25")
    assert (r.release_date, r.source) == (D(2008, 12, 1), "rule")
    assert not r.documented
    assert _rel("2009-03-10") == (D(2009, 3, 13), "rule")


def test_unscheduled_closure_overrides_a_stale_calendar(no_store):
    """The 2018 calendar (captured in October) lists Friday 12-07; federal offices closed
    on Wednesday 12-05. The answer is the rule's Monday, flagged as a rule."""
    r = R.release_date("2018-12-04")
    assert (r.release_date, r.source) == (D(2018, 12, 10), "rule")
    assert "2018-12-07" in r.note and "2018-12-05" in r.note


def test_announced_dates_beat_the_calendar(no_store):
    assert _rel("2021-06-15") == (D(2021, 6, 21), "announced")      # first Juneteenth
    assert _rel("2025-01-07") == (D(2025, 1, 13), "announced")      # Day of Mourning
    assert _rel("2014-07-01") == (D(2014, 7, 4), "announced")       # published early
    assert _rel("2008-12-22") == (D(2008, 12, 29), "announced")     # no calendar that year


# ── the disruption windows ──────────────────────────────────────────────────
def test_2013_shutdown(no_store):
    assert _rel("2013-09-24") == (D(2013, 9, 27), "archived")
    assert _rel("2013-10-01") == (D(2013, 10, 25), "announced")
    for d in ("2013-10-08", "2013-10-15", "2013-10-22", "2013-10-29"):
        r = R.release_date(d)
        assert (r.release_date, r.source) == (D(2013, 11, 8), "bound")
        assert "6745-13" in r.note and not r.documented
    assert _rel("2013-11-05") == (D(2013, 11, 8), "archived")


def test_2018_19_shutdown(no_store):
    assert _rel("2018-12-18") == (D(2018, 12, 21), "archived")
    assert _rel("2018-12-24") == (D(2019, 2, 1), "announced")
    backlog = ["2018-12-31", "2019-01-08", "2019-01-15", "2019-01-22", "2019-01-29",
               "2019-02-05", "2019-02-12", "2019-02-19", "2019-02-26"]
    got = [R.release_date(d) for d in backlog]
    assert {r.source for r in got} == {"inferred"}
    # one on Tuesday and one on Friday, in order, from the Tuesday after February 1
    assert [r.release_date for r in got] == [
        D(2019, 2, 5), D(2019, 2, 8), D(2019, 2, 12), D(2019, 2, 15), D(2019, 2, 19),
        D(2019, 2, 22), D(2019, 2, 26), D(2019, 3, 1), D(2019, 3, 5)]
    # and the sequence lands exactly on the normal schedule
    assert _rel("2019-03-05") == (D(2019, 3, 8), "archived")


def test_2023_ion_outage(no_store):
    assert _rel("2023-01-24") == (D(2023, 1, 27), "archived")
    assert _rel("2023-01-31") == (D(2023, 2, 24), "announced")
    assert _rel("2023-02-28") == (D(2023, 3, 14), "announced")
    assert _rel("2023-03-14") == (D(2023, 3, 21), "announced")
    assert _rel("2023-03-21") == (D(2023, 3, 24), "archived")


def test_2025_shutdown(no_store):
    assert _rel("2025-09-23") == (D(2025, 9, 26), "archived")
    assert _rel("2025-09-30") == (D(2025, 11, 19), "announced")     # 50 days, not 3
    assert _rel("2025-11-10") == (D(2025, 12, 10), "announced")
    assert _rel("2025-12-23") == (D(2025, 12, 29), "announced")
    # the 13 report dates of the window; 11-11 was a holiday, so that report is Monday's
    reports = [d for d in pd.date_range("2025-09-30", "2025-12-23", freq="W-TUE")
               if d != pd.Timestamp("2025-11-11")] + [pd.Timestamp("2025-11-10")]
    window = R.release_dates(reports)
    assert len(window) == 13 and (window["source"] == "announced").all()
    assert window["release_date"].is_monotonic_increasing


# ── the biweekly era ────────────────────────────────────────────────────────
def test_biweekly_pair_shares_one_documented_release(no_store):
    early, late = R.release_date("1998-03-03"), R.release_date("1998-03-10")
    assert early.release_date == late.release_date == D(1998, 3, 13)
    assert early.source == late.source == "archived"
    assert (early.release_date - early.report_date).days == 10      # read a week early at +3
    assert (late.release_date - late.report_date).days == 3
    assert "every other Friday" in early.note


def test_last_biweekly_and_first_weekly_release(no_store):
    assert _rel("2000-09-26") == (D(2000, 10, 6), "archived")
    assert _rel("2000-10-03") == (D(2000, 10, 6), "archived")
    assert _rel("2000-10-10") == (D(2000, 10, 13), "archived")
    assert _rel("2000-10-17") == (D(2000, 10, 20), "archived")


def test_biweekly_holiday_delay(no_store):
    assert _rel("1997-06-24") == (D(1997, 7, 7), "archived")
    assert _rel("1997-07-01") == (D(1997, 7, 7), "archived")


def test_early_1997_phase_is_inferred_not_documented(no_store):
    for d in ("1997-01-07", "1997-01-14"):
        r = R.release_date(d)
        assert (r.release_date, r.source) == (D(1997, 1, 17), "inferred")
        assert not r.documented
    assert _rel("1997-04-01") == (D(1997, 4, 11), "archived")


def test_pre_1997_pairing_is_a_bound_naming_both_dates(no_store):
    """Nothing fixes which Tuesdays were paired before 1997. Both candidates are named
    and the later one is returned, never the documented phase presented as fact."""
    a, b = R.release_date("1994-03-01"), R.release_date("1994-03-08")
    assert (a.release_date, a.source) == (D(1994, 3, 11), "bound")
    assert (b.release_date, b.source) == (D(1994, 3, 18), "bound")
    assert "1994-03-04" in a.note and "1994-03-11" in a.note
    assert "1994-03-11" in b.note and "1994-03-18" in b.note
    assert not a.documented
    first = R.release_date("1992-10-06")
    assert (first.release_date, first.source) == (D(1992, 10, 16), "bound")
    # the report before the first documented release: either 01-03 or 01-17
    assert _rel("1996-12-31") == (D(1997, 1, 17), "bound")


def test_bound_is_never_earlier_than_either_pairing(no_store):
    same, opposite, _ = R._biweekly_lists()
    for t in pd.date_range("1992-10-06", "1996-12-31", freq="W-TUE"):
        d = t.date()
        r = R.release_date(d)
        floor = d + dt.timedelta(days=3)
        assert r.source == "bound"
        assert r.release_date == max(R._first_on_or_after(same, floor),
                                     R._first_on_or_after(opposite, floor))
        assert 10 <= (r.release_date - d).days <= 17


# ── where no date is given ──────────────────────────────────────────────────
def test_before_weekly_reports_no_date_is_invented(no_store):
    for d in ("1986-01-15", "1990-06-15", "1992-09-30"):
        r = R.release_date(d)
        assert r.release_date is None and r.source == "unknown"
        assert "conflict" in r.note


def test_semiweekly_era_is_unknown_without_a_store(no_store):
    r = R.release_date("2026-12-14")
    assert r.release_date is None and r.source == "unknown"
    assert _rel("2026-12-08") == (D(2026, 12, 11), "rule")


# ── the store's table comes first, unchanged ────────────────────────────────
def _write_schedule(rows):
    from cotdata import vintage_schedule as vs
    vs.write_release_schedule(pd.DataFrame(
        [{"report_date": pd.Timestamp(a), "release_date": pd.Timestamp(b), "source": s,
          "note": n, "ingested_at": pd.Timestamp("2026-12-20", tz="UTC")}
         for a, b, s, n in rows]))


def test_store_rows_win_and_keep_their_precedence(store_env):
    _write_schedule([
        ("2026-11-24", "2026-11-30", "scheduled", "delayed by a federal holiday"),
        ("2026-11-24", "2026-11-30", "published", "weekly-static Last-Modified (x)"),
        ("2025-09-30", "2025-11-19", "announced", "CFTC special announcement 2025-12-09"),
        ("2025-09-30", "2025-10-03", "scheduled", "published CFTC release schedule"),
        ("2026-12-14", "2026-12-16", "published", "weekly-static Last-Modified (y)"),
        # a store row is returned as stored even where the packaged history disagrees
        ("2010-11-09", "2010-11-16", "scheduled", "hand-seeded"),
    ])
    r = R.release_date("2026-11-24")
    assert (r.release_date, r.source, r.note) == (
        D(2026, 11, 30), "published", "weekly-static Last-Modified (x)")
    assert _rel("2025-09-30") == (D(2025, 11, 19), "announced")
    assert _rel("2026-12-14") == (D(2026, 12, 16), "published")
    assert _rel("2010-11-09") == (D(2010, 11, 16), "scheduled")
    # no row for this report: the packaged history answers
    assert _rel("2010-11-16") == (D(2010, 11, 19), "archived")
    # and the packaged history alone on request
    assert _rel("2010-11-09", schedule=False) == (D(2010, 11, 15), "archived")
    assert _rel("2026-12-14", schedule=False) == (None, "unknown")


def test_reading_does_not_write_the_store(store_env):
    R.release_dates(["2010-11-09", "2019-01-15"])
    assert list(store_env.iterdir()) == []


def test_an_explicit_schedule_frame_is_used(no_store):
    frame = pd.DataFrame([{"report_date": pd.Timestamp("2009-03-10"),
                           "release_date": pd.Timestamp("2009-03-16"),
                           "source": "scheduled", "note": "x"}])
    assert _rel("2009-03-10", schedule=frame) == (D(2009, 3, 16), "scheduled")
    assert _rel("2009-03-17", schedule=frame) == (D(2009, 3, 20), "rule")


# ── the frame and the CLI ───────────────────────────────────────────────────
def test_release_dates_frame(no_store):
    out = R.release_dates(["2019-01-15", "1990-06-15", "2010-11-09", "2019-01-15"])
    assert list(out.columns) == ["release_date", "source", "note"]
    assert out.index.name == "report_date" and len(out) == 3
    assert out.index.is_monotonic_increasing
    assert pd.isna(out.loc["1990-06-15", "release_date"])
    assert out.loc["2010-11-09", "release_date"] == pd.Timestamp("2010-11-15")
    assert list(out["source"]) == ["unknown", "archived", "inferred"]
    strict = out[out["source"].isin(R.DOCUMENTED)]
    assert list(strict.index) == [pd.Timestamp("2010-11-09")]


def test_cli_lookup_needs_no_store(no_store, capsys):
    from cotdata import vintage_cli
    assert vintage_cli.main_schedule(["lookup", "2013-10-01", "1990-06-15"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].split()[:3] == ["1990-06-15", "-", "unknown"]
    assert lines[1].split()[:3] == ["2013-10-01", "2013-10-25", "announced"]


def test_other_schedule_commands_still_require_the_store(no_store):
    from cotdata import vintage_cli
    with pytest.raises(RuntimeError, match="COTDATA_STORE"):
        vintage_cli.main_schedule(["backfill"])
