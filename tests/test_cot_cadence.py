"""get_cot's cadence gate: one row a week by default across the CFTC's semiweekly cutover.

From the release of Wednesday 2026-12-16 the CFTC publishes two reports a week, a Monday
snapshot on Wednesday and a Wednesday snapshot on Friday. The store keeps both. What these
tests pin:

- the default read is still one row a week, on every path through get_cot;
- history is untouched, including the holiday weeks whose only report is Monday-dated;
- a row the weekly read has returned is never withdrawn by a later report;
- the second observation is there for a caller who asks for it by name.
"""
import numpy as np
import pandas as pd
import pytest

from cotdata import cot
from cotdata.registry import Symbol

IDX = "Report_Date_as_MM_DD_YYYY"
# The last two weekly Tuesdays, then the first two semiweekly weeks as published:
# Mon 12-14 (released Wed 12-16), Wed 12-16 (released Fri 12-18), Mon 12-21, Wed 12-23.
WEEKLY = ["2026-12-01", "2026-12-08"]
MONDAYS = ["2026-12-14", "2026-12-21"]
WEDNESDAYS = ["2026-12-16", "2026-12-23"]
ALL = sorted(WEEKLY + MONDAYS + WEDNESDAYS)


def _frame(dates, oi=None, code="PRIM"):
    oi = list(range(100, 100 + 10 * len(dates), 10)) if oi is None else oi
    return pd.DataFrame({
        "CFTC_Contract_Market_Code": [code] * len(dates),
        "Open_Interest_All": oi,
        "Dealer_Positions_Long_All": [v // 10 for v in oi],
        "Change_in_Open_Interest_All": ["x"] * len(dates),
    }, index=pd.DatetimeIndex(dates, name=IDX))


def _serve(monkeypatch, frames, reader="read_cot_legacy"):
    monkeypatch.setattr(f"cotdata.store.{reader}",
                        lambda key: frames.get(key, pd.DataFrame()).copy())


def _dates(df):
    return [d.strftime("%Y-%m-%d") for d in df.index]


# ── weekly_view, the rule itself ────────────────────────────────────────────
def test_cutover_date_is_the_first_monday_snapshot():
    assert cot.SEMIWEEKLY_FROM == pd.Timestamp("2026-12-14")
    assert cot.SEMIWEEKLY_FROM.day_name() == "Monday"


def test_weekly_view_drops_the_monday_snapshots_and_keeps_the_rest():
    out = cot.weekly_view(_frame(ALL))
    assert _dates(out) == WEEKLY + WEDNESDAYS
    assert all(d.day_name() != "Monday" for d in out.index[out.index >= cot.SEMIWEEKLY_FROM])


def test_weekly_view_leaves_historical_monday_reports_alone():
    """Holiday weeks before the cutover are Monday-dated and are the only report that week."""
    holiday = _frame(["2018-12-18", "2018-12-24", "2018-12-31", "2019-01-08", "2026-12-07"])
    assert pd.Timestamp("2018-12-24").day_name() == "Monday"
    assert pd.Timestamp("2026-12-07").day_name() == "Monday"       # the last one before the cutover
    pd.testing.assert_frame_equal(cot.weekly_view(holiday), holiday)


def test_weekly_view_is_the_identity_on_a_weekly_frame():
    weekly = _frame(WEEKLY)
    assert cot.weekly_view(weekly) is weekly


def test_weekly_view_never_withdraws_a_row_it_has_returned():
    """Feed the reports in the order they are published. Each read must extend the last."""
    seen = []
    for n in range(1, len(ALL) + 1):
        now = _dates(cot.weekly_view(_frame(ALL[:n], oi=list(range(n)))))
        assert now[:len(seen)] == seen, f"a later report rewrote the weekly series at step {n}"
        seen = now
    assert seen == WEEKLY + WEDNESDAYS


def test_weekly_view_leaves_a_holiday_week_empty_rather_than_substituting():
    """A week that only ever gets its Monday snapshot has no weekly row."""
    out = cot.weekly_view(_frame(WEEKLY + ["2026-12-14", "2026-12-16", "2026-12-21", "2026-12-30"]))
    assert _dates(out) == WEEKLY + ["2026-12-16", "2026-12-30"]


def test_weekly_view_passes_through_what_it_cannot_judge():
    empty = pd.DataFrame()
    assert cot.weekly_view(empty) is empty
    plain = pd.DataFrame({"Open_Interest_All": [1, 2]})             # RangeIndex, no dates
    assert cot.weekly_view(plain) is plain


# ── get_cot: every path reads weekly by default ─────────────────────────────
def test_default_read_is_weekly_and_all_returns_every_report(monkeypatch):
    _serve(monkeypatch, {"ZZTOP": _frame(ALL)})
    assert _dates(cot.get_cot("ZZTOP")) == WEEKLY + WEDNESDAYS          # unregistered key
    assert _dates(cot.get_cot("ZZTOP", cadence="weekly")) == WEEKLY + WEDNESDAYS
    assert _dates(cot.get_cot("ZZTOP", cadence="all")) == ALL


def test_unknown_cadence_raises(monkeypatch):
    _serve(monkeypatch, {"ZZTOP": _frame(ALL)})
    with pytest.raises(ValueError, match="Unknown cadence"):
        cot.get_cot("ZZTOP", cadence="daily")


def test_cadence_is_keyword_only():
    with pytest.raises(TypeError):
        cot.get_cot("ZZTOP", "legacy", None, None, "all")


@pytest.mark.parametrize("report,combined,reader", [
    ("legacy", None, "read_cot_legacy"), ("disagg", None, "read_cot_disagg"),
    ("tff", None, "read_cot_tff"), ("supplemental", None, "read_cot_supplemental"),
    ("legacy", True, "read_cot_legacy_combined"), ("disagg", True, "read_cot_disagg_combined"),
    ("tff", True, "read_cot_tff_combined"),
])
def test_all_seven_series_are_gated(monkeypatch, report, combined, reader):
    _serve(monkeypatch, {"ZZTOP": _frame(ALL)}, reader)
    assert _dates(cot.get_cot("ZZTOP", report=report, combined=combined)) == WEEKLY + WEDNESDAYS
    assert _dates(cot.get_cot("ZZTOP", report=report, combined=combined, cadence="all")) == ALL


def test_stitched_symbol_is_gated(monkeypatch):
    sym = Symbol(internal="XX", asset_class="Metals", is_equity=False, cftc_code="PRIM",
                 hist_codes=("OLD",))
    monkeypatch.setitem(cot.REGISTRY, "XX", sym)
    _serve(monkeypatch, {"XX_PRIM": _frame(ALL), "XX_OLD": _frame(["2026-11-24"], code="OLD")})
    assert _dates(cot.get_cot("XX")) == ["2026-11-24"] + WEEKLY + WEDNESDAYS
    assert _dates(cot.get_cot("XX", cadence="all")) == ["2026-11-24"] + ALL


@pytest.fixture
def summed(monkeypatch):
    sym = Symbol(internal="XX", asset_class="Equities", is_equity=True, cftc_code="MINI",
                 sum_codes=(("BIG", 5.0),))
    monkeypatch.setitem(cot.REGISTRY, "XX", sym)
    _serve(monkeypatch, {"XX_MINI": _frame(ALL, oi=[100, 110, 120, 130, 140, 150], code="MINI"),
                         "XX_BIG": _frame(ALL, oi=[10, 10, 10, 10, 10, 10], code="BIG")},
           "read_cot_tff")


def test_summed_symbol_is_gated_and_its_changes_are_week_over_week(summed):
    """The filter runs before the sum, so the recomputed change skips the Monday row."""
    out = cot.get_cot("XX", report="tff")
    assert _dates(out) == WEEKLY + WEDNESDAYS
    assert list(out["Open_Interest_All"]) == [150, 160, 180, 200]
    chg = out["Change_in_Open_Interest_All"]
    assert np.isnan(chg.iloc[0]) and list(chg.iloc[1:]) == [10, 20, 20]
    # On "all" the same column is report over report, half the size from the cutover on.
    every = cot.get_cot("XX", report="tff", cadence="all")
    assert list(every["Change_in_Open_Interest_All"].iloc[1:]) == [10, 10, 10, 10, 10]


def test_single_listing_read_is_gated(summed):
    assert _dates(cot.get_cot("XX", report="tff", listing="BIG")) == WEEKLY + WEDNESDAYS
    assert _dates(cot.get_cot("XX", report="tff", listing="primary")) == WEEKLY + WEDNESDAYS
    assert _dates(cot.get_cot("XX", report="tff", listing="BIG", cadence="all")) == ALL
