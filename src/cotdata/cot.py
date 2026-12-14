"""Consumer COT API. Reads weekly CFTC positioning the producer wrote.

NOTE: the positioning-INDEX computation and the trading signals stay in
cot-analyzer (CotIndexer / metrics) — cotdata owns only the raw data. This
returns the cleaned weekly COT table; the indexer builds indices on top.

"Weekly" is a property of the READ since 2026-12-16, not of the store: the CFTC went
to two reports a week and the store keeps both, see ``weekly_view`` and ADR-0004.
"""
import re

import numpy as np
import pandas as pd

from . import store
from .registry import REGISTRY, hist_code_scales, sum_code_scales

_CODE_COL = "CFTC_Contract_Market_Code"   # Legacy schema contract-code column
_OI_COL = "Open_Interest_All"             # present in all four report schemas
# Columns denominated in CONTRACTS, the only ones a contract-size scale applies to.
# Trader counts, concentration ratios and percent-of-OI columns are invariant to the
# unit and must not be scaled (the hist scale once multiplied legacy Traders_*
# by the lumber 4.0 and the grain 0.2, so corn showed 72 traders in 1997).
_COUNT_RE = re.compile(r"^Open_Interest_All$|_Positions_|^Change_in_")
_PCT_RE = re.compile(r"^Pct_of_OI_(.+)_(Long|Short|Spread)_All$")
_CHANGE_RE = re.compile(r"^Change_in_(.+)_(Long|Short|Spread)_All$")


def _count_cols(df: pd.DataFrame) -> list:
    return [c for c in df.columns
            if _COUNT_RE.search(c) and pd.api.types.is_numeric_dtype(df[c])]


def _scale_counts(df: pd.DataFrame, scale) -> pd.DataFrame:
    """Multiply contract-denominated columns by `scale` (a float or a per-row Series)."""
    cols = _count_cols(df)
    if cols:
        df[cols] = df[cols].mul(scale, axis=0) if isinstance(scale, pd.Series) \
            else df[cols] * scale
    return df


def _row_scales(index: pd.DatetimeIndex, entries) -> pd.Series:
    """Per-row scale for one listing from its (scale, from_date) entries. The undated
    entry covers everything; each dated entry takes over from its date. Rows no entry
    covers come back NaN and are dropped by the caller."""
    s = pd.Series(np.nan, index=index, dtype=float)
    for scale, start in sorted(entries, key=lambda e: (e[1] is not None, e[1] or "")):
        if start is None:
            s[:] = scale
        else:
            s[index >= pd.Timestamp(start)] = scale
    return s


def _add_listings(base: pd.DataFrame, sym, read_fn) -> pd.DataFrame:
    """Add the symbol's parallel listings (sum_codes) to `base`, week by week.

    Contract-denominated columns are scaled into the primary's units and summed
    (weeks a listing reports alone extend the series). Trader counts take the max
    across listings, a lower bound on distinct traders. Percent-of-OI and
    Change_in_* columns are recomputed from the sums as floats. Concentration
    ratios and the text metadata stay the primary's, NaN where the primary has no
    row. The code column is the primary's throughout.
    """
    by_code = {}
    for code, scale, start in sum_code_scales(sym.sum_codes):
        by_code.setdefault(code, []).append((scale, start))
    extras = []
    for code, entries in by_code.items():
        f = read_fn(f"{sym.internal}_{code}")
        if f.empty:
            continue
        f = f[~f.index.duplicated(keep="first")].copy()
        sc = _row_scales(f.index, entries)
        f = _scale_counts(f[sc.notna()], sc.dropna())
        extras.append(f)
    if not extras:
        return base
    frames = ([base] if not base.empty else []) + extras
    idx = frames[0].index
    for f in frames[1:]:
        idx = idx.union(f.index)
    idx = idx.sort_values()

    out = base.reindex(idx)
    meta = [c for c in out.columns if not pd.api.types.is_numeric_dtype(out[c])
            and not c.startswith(("Change_in_", "Traders_"))]
    for f in extras:                      # text metadata from a listing where primary is absent
        out[meta] = out[meta].combine_first(f.reindex(idx)[meta]) if meta else out[meta]
    if _CODE_COL in out.columns:
        out[_CODE_COL] = sym.cftc_code

    counts = sorted({c for f in frames for c in _count_cols(f)
                     if not c.startswith("Change_in_")})
    total = sum(f.reindex(idx)[[c for c in counts if c in f.columns]]
                 .reindex(columns=counts).fillna(0.0) for f in frames)
    out[counts] = total

    traders = sorted({c for f in frames for c in f.columns if c.startswith("Traders_")})
    for c in traders:
        cols = [pd.to_numeric(f.reindex(idx)[c], errors="coerce") for f in frames if c in f.columns]
        out[c] = pd.concat(cols, axis=1).max(axis=1)

    for c in list(out.columns):
        if c == "Pct_of_Open_Interest_All":
            out[c] = 100.0
        elif (m := _PCT_RE.match(c)):
            pos = f"{m.group(1)}_Positions_{m.group(2)}_All"
            out[c] = 100.0 * out[pos] / out[_OI_COL] if pos in out.columns else np.nan
        elif c == "Change_in_Open_Interest_All":
            out[c] = out[_OI_COL].diff()
        elif (m := _CHANGE_RE.match(c)):
            pos = f"{m.group(1)}_Positions_{m.group(2)}_All"
            out[c] = out[pos].diff() if pos in out.columns else np.nan
    return out


# ── Cadence ───────────────────────────────────────────────────────────────
# The CFTC published one report a week, Tuesday-dated and released Friday, until the
# release of Wednesday 2026-12-16. From then it publishes two: a Monday snapshot on
# Wednesday and a Wednesday snapshot on Friday (release 9316-26). The producer stores
# every row. What a READER gets is a separate question, because every consumer written
# before the change counts its lookbacks in rows: a "52-week" window over two rows a
# week is a 26-week window, and nothing errors. Measured before the cutover on a store
# holding identical positions at both cadences, four semiweekly weeks moved 147 of 2056
# newest-row index values by more than 10 points and changed the deployed setup list
# (docs/handoffs/2026-10-28-cot-semiweekly-impact.md, amendment 2).
#
# So the default read stays weekly and the second observation is something a caller
# asks for by name. See ADR-0004.
SEMIWEEKLY_FROM = pd.Timestamp("2026-12-14")   # the first Monday snapshot
CADENCES = ("weekly", "all")


def weekly_view(df: pd.DataFrame) -> pd.DataFrame:
    """One row a week from a frame that may hold two: drop the Monday snapshots.

    From ``SEMIWEEKLY_FROM`` on, a Monday-dated row is the mid-week extra and the
    Wednesday-dated row released on Friday continues the weekly series. Everything
    before that date is returned untouched.

    DATED, not a bare weekday test: holiday weeks have always produced Monday-dated
    reports (702 market-rows across the futures-only files since 2004), each of them the
    only report of its week.

    Not "the latest row of each week" either. That rule would return the Monday row
    from Wednesday until Friday and then swap it for the Wednesday one, so a reader
    would see a value and later see it replaced. A row this returns is never
    withdrawn by a later report.

    A week whose Wednesday snapshot is never published (a holiday week) simply has no
    row, as a missed report week always has. A frame without a DatetimeIndex is
    returned as is.
    """
    if df.empty or not isinstance(df.index, pd.DatetimeIndex):
        return df
    extra = (df.index >= SEMIWEEKLY_FROM) & (df.index.dayofweek == 0)
    return df[~extra] if extra.any() else df


# Each report's natural basis. Legacy, Disaggregated and TFF are published on both bases
# and default to futures-only, which is what every existing consumer reads; the
# Supplemental exists only on the combined basis. ``combined=None`` means "the natural one".
NATURAL_BASIS = {"legacy": False, "disagg": False, "tff": False, "supplemental": True}

# (report, combined) -> the store reader's NAME, resolved on each call so a test that
# monkeypatches ``store.read_cot_legacy`` is honoured.
_READERS = {
    ("legacy", False): "read_cot_legacy",
    ("disagg", False): "read_cot_disagg",
    ("tff", False): "read_cot_tff",
    ("supplemental", True): "read_cot_supplemental",
    ("legacy", True): "read_cot_legacy_combined",
    ("disagg", True): "read_cot_disagg_combined",
    ("tff", True): "read_cot_tff_combined",
}


def get_cot(name: str, report: str = "legacy", combined: bool | None = None,
            listing: str | None = None, *, cadence: str = "weekly") -> pd.DataFrame:
    """Read a symbol's weekly COT history with predecessor code stitching.

    name: the internal pipeline symbol, e.g. 'ES' or 'GC'.
    report: 'legacy' (default), 'disagg' (commodities), 'tff' (financials), or
    'supplemental' (13 agricultural markets, index traders split out).
    combined: which basis. None (default) is the report's natural basis: futures-only
    for legacy/disagg/tff, futures-and-options combined for supplemental. True reads the
    combined series of legacy/disagg/tff (``cot_*_combined/``); False on 'supplemental'
    raises, because the CFTC publishes no futures-only Supplemental.

    Returns:
    DataFrame indexed by date. The columns depend on the `report` requested:
      - legacy: Open_Interest_All, NonComm_Positions_Long_All, Comm_Positions_Long_All, etc.
      - disagg: Open_Interest_All, Prod_Merc_Positions_Long_All, M_Money_Positions_Long_All, etc.
      - tff: Open_Interest_All, Dealer_Positions_Long_All, Lev_Money_Positions_Long_All, etc.
      - supplemental: Open_Interest_All, CIT_Positions_Long_All,
        NComm_Positions_Long_All_NoCIT, Comm_Positions_Long_All_NoCIT, etc.
    If no data exists, returns an empty DataFrame.

    Futures-and-options COMBINED open interest is a different quantity from futures-only
    for the same market and week (it counts delta-weighted option equivalents), so do not
    difference or ratio across bases, or across reports on different bases, without
    accounting for that. By default 'supplemental' is the only combined read.

    listing: which of the symbol's listings to read. None (default) is the whole market:
    the primary code, its hist_codes predecessors stitched behind it, and its sum_codes
    listings (full-size, micro) added in primary units. "primary" drops the sum_codes
    listings and keeps the stitched primary alone (the E-mini by itself, as most
    published COT indexes read it). A CFTC code from the symbol's sum_codes returns that
    one listing in its OWN contract units, unscaled and unstitched (e.g. ES "13874U", the
    Micro E-mini), so its counts must not be added to or differenced against another
    listing's.

    cadence: "weekly" (default) returns one row a week, which is what this function has
    always returned; since the CFTC went semiweekly on 2026-12-16 that means the Monday
    snapshots are left out (see ``weekly_view``). "all" returns every stored report, two a
    week from the cutover on. Row-counted lookbacks, ``.diff()`` as a weekly change and
    anything else written against a weekly frame are wrong on "all" without being told so.
    The filter is applied to each listing as it is read, before stitching and summing, so
    the ``Change_in_*`` columns a summed market recomputes are week over week on "weekly".
    Columns the CFTC supplies (``Change_in_*`` on a single listing) are passed through as
    published, and what period they cover after the cutover has not been verified.
    """
    if cadence not in CADENCES:
        raise ValueError(f"Unknown cadence: {cadence!r}. Expected one of {CADENCES}")
    sym = REGISTRY.get(name)
    if sym is None:                       # allow lookup by primary CFTC code, not just symbol
        sym = next((s for s in REGISTRY.values() if s.cftc_code == name), None)

    if report not in NATURAL_BASIS:
        raise ValueError(f"Unknown report type: {report}. Expected 'legacy', 'disagg', "
                         f"'tff', or 'supplemental'")
    if combined is None:
        combined = NATURAL_BASIS[report]
    reader = _READERS.get((report, bool(combined)))
    if reader is None:
        raise ValueError(f"report={report!r} is published only on the futures-and-options "
                         f"combined basis; there is no futures-only series to read")
    read_raw = getattr(store, reader)
    read_fn = read_raw if cadence == "all" else (lambda key: weekly_view(read_raw(key)))

    if sym is None or not sym.cftc_code:
        if listing is not None:
            raise ValueError(f"listing= needs a registry symbol; {name!r} is not one")
        return read_fn(name)
    if listing not in (None, "primary"):
        codes = {code for code, _, _ in sum_code_scales(sym.sum_codes)}
        if listing not in codes:
            raise ValueError(f"{listing!r} is not a sum_codes listing of {sym.internal} "
                             f"(listings: {sorted(codes) or 'none'}; or None / 'primary')")
        return read_fn(f"{sym.internal}_{listing}")
    primary = read_fn(f"{sym.internal}_{sym.cftc_code}")
    stitched = _stitch_predecessors(primary, sym, read_fn) if sym.hist_codes else primary
    if listing == "primary" or not sym.sum_codes:
        return stitched
    return _add_listings(stitched, sym, read_fn)


def _stitch_predecessors(primary: pd.DataFrame, sym, read_fn) -> pd.DataFrame:
    """Splice hist_codes predecessors chronologically behind the primary code."""
    frames = [primary]                    # primary first → wins ties on overlap weeks
    for hc, scale in hist_code_scales(sym.hist_codes):
        h = read_fn(f"{sym.internal}_{hc}")
        if h.empty:
            continue
        h = h.copy()
        if scale != 1.0:                  # bridge a contract-size change (contract counts only)
            h = _scale_counts(h, scale)
        if _CODE_COL in h.columns:        # present predecessor rows under the primary code
            h[_CODE_COL] = sym.cftc_code
        frames.append(h)
    frames = [f for f in frames if not f.empty]
    if len(frames) < 2:                   # nothing to stitch (predecessor files absent,
        return primary                    # e.g. before the producer's next run): primary as-is
    combined = pd.concat(frames)
    # Overlap weeks (a hand-off between codes) keep the row with the larger SCALED
    # open interest, not the primary code. At the 2017 Russell hand-off the primary
    # (CME) reported 13k contracts against ICE's 567k for four weeks, and "primary
    # wins" printed that 2% slice of the market as the market. A stable sort keeps
    # concat order (primary first) as the tie-break, and frames without an OI column
    # degrade to exactly the old primary-wins behaviour.
    if _OI_COL in combined.columns:
        combined = combined.sort_values(_OI_COL, ascending=False, kind="stable",
                                        na_position="last")
    combined = combined[~combined.index.duplicated(keep="first")].sort_index()
    return combined
