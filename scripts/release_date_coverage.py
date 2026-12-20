"""Measure cotdata.release_dates against a real store: which source answers how many
report dates, how often the release is later than report date + 3 days, and where the
rule and the CFTC's archived calendars disagree.

    COTDATA_STORE=~/code/cotdata_store python scripts/release_date_coverage.py

Reads only. The figures in docs/analysis/2026-12-20-release-date-history.md are this
script's output.
"""
import datetime as dt
import glob

import pandas as pd

from cotdata import config
from cotdata import release_dates as R
from cotdata.vintage_schedule import derive_release_date

dates = set()
for f in glob.glob(str(config.store_root() / "cot_legacy" / "*.parquet")):
    dates |= set(pd.read_parquet(f).index.normalize())
dates = pd.DatetimeIndex(sorted(dates))
print(f"{len(dates)} distinct Legacy report dates, {dates.min().date()} to {dates.max().date()}")
for label, sched in (("package alone", False), ("with the store's table", None)):
    t = R.release_dates(dates, schedule=sched)
    print(label, t["source"].value_counts().to_dict())
t = R.release_dates(dates, schedule=None)
t["derived"] = [pd.Timestamp(derive_release_date(d)) for d in t.index]
k = t[t["release_date"].notna()]
late = k[k["release_date"] > k["derived"]]
print(f"dated: {len(k)}; released later than report date + 3: {len(late)}")
for name, lo, hi in (("1992-10-06..2000-10-09", "1992-10-06", "2000-10-09"),
                     ("2000-10-10 on", "2000-10-10", "2099")):
    era, era_late = k.loc[lo:hi], late.loc[lo:hi]
    gap = (era_late["release_date"] - era_late["derived"]).dt.days
    print(f"  {name}: {len(era_late)} of {len(era)}, median {gap.median():.0f} days later, "
          f"max {gap.max()}")
    print("    by source:", era_late["source"].value_counts().to_dict())
early = k[k["release_date"] < k["derived"]]
print("released EARLIER than +3:", [(str(i.date()), str(r.release_date.date()), r.source) for i, r in early.iterrows()])
cal = R.archived_calendar()[0]
w = [d.date() for d in dates if dt.date(2000, 10, 10) <= d.date() < dt.date(2026, 12, 14)]
cov = [(d, R._first_on_or_after(cal, d + dt.timedelta(days=3))) for d in w]
cov = [(d, c) for d, c in cov if c and (c - d).days <= 10]
bad = [(str(d), str(c), str(R.rule_release_date(d))) for d, c in cov if c != R.rule_release_date(d)]
print(f"weekly-era report dates {len(w)}; covered by an archived calendar {len(cov)}; rule differs on {len(bad)}: {bad}")
