"""Build ``src/cotdata/release_history.csv`` from the CFTC's own archived release calendars.

The CFTC publishes one release calendar a year and replaces it, so past calendars survive
only in the Internet Archive. This script fetches a pinned list of captures (exact Wayback
timestamps, below), parses the futures-only release dates out of each, and writes one row
per release date with the capture it was read from. Nothing here is inferred: a date is in
the output only if a CFTC page lists it.

    python scripts/build_release_history.py --cache /tmp/cftc_calendars

``--cache`` keeps the raw pages so a rerun is offline. The output is committed; rerun this
only to add a year or to check the transcription (the run is deterministic, so a clean
``git diff`` afterwards is the check).

Three page layouts, one parser each:

- 1997 to 2002: a two-column table, futures-only on the left, combined on the right. Only
  the left column is read. Through 2000-10-06 the futures-only report came out every other
  Friday carrying two Tuesdays; weekly from 2000-10-13.
- 2003 to 2007: one column of spelled-out dates ("Monday November 29, 2004*").
- 2010 on: a month grid ("November 5 15* 19 29*").

The 2008 and 2009 calendars were not captured (the old address stopped answering in 2007
and the new one was first captured in April 2010), so those years are absent on purpose.

Where two captures list the same release week the later capture wins, because the page is
a "tentative schedule" the CFTC edits during the year (the 2003 page gained a Monday
2003-09-22 release after Hurricane Isabel closed federal offices).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import re
import time
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "cotdata" / "release_history.csv"
WAYBACK = "http://web.archive.org/web/{ts}id_/{url}"

_DEA = "http://www.cftc.gov:80/dea/calendar/"
_COT = "http://www.cftc.gov:80/dea/deacotcalendar.htm"
_NEW = "http://www.cftc.gov/MarketReports/CommitmentsofTraders/ReleaseSchedule/index.htm"

# (layout, year the page is for or None, Wayback timestamp, original URL)
CAPTURES = [
    ("two_column", 1997, "20010421102851", _DEA + "deacalendar97.htm"),
    ("two_column", 1998, "20010421103939", _DEA + "deacalendar98.htm"),
    ("two_column", 1999, "20010421103850", _DEA + "deacalendar99.htm"),
    ("two_column", 2000, "20010421102518", _DEA + "deacalendar00.htm"),
    ("two_column", 2001, "20030212162707", _DEA + "deacalendar2001.htm"),
    ("two_column", 2002, "20030203195256", _DEA + "deacalendar2002.htm"),
    ("long_form", None, "20031121165218", _DEA + "deacalendarlatest.htm"),
    ("long_form", None, "20040214153319", _COT),
    ("long_form", None, "20040806001551", _COT),
    ("long_form", None, "20041212024019", _COT),
    ("long_form", None, "20041230140803", _COT),
    ("long_form", None, "20050728233812", _COT),
    ("long_form", None, "20051204062059", _COT),
    ("long_form", None, "20060404085654", _COT),
    ("long_form", None, "20061207170441", _COT),
    ("long_form", None, "20070203021817", _COT),
] + [("month_grid", None, ts, _NEW) for ts in (
    "20100729020822", "20101215222717", "20110728233039", "20111219201358",
    "20120801033238", "20121223092651", "20130801152833", "20131224055828",
    "20140803120517", "20150103222559", "20150810175458", "20151228050842",
    "20160803064017", "20161202114809", "20170726071500", "20171217042724",
    "20181026195851", "20190716181526", "20200108001415", "20200727103806",
    "20201203231841", "20210618045840", "20220110070736", "20220926054302",
    "20230128132242", "20230929025857", "20231022202048", "20240805170753",
    "20241218215316", "20250830085239")]

_MONTHS = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"], start=1)}
_MONTH_RE = "|".join(_MONTHS)


def fetch(ts: str, url: str, cache: Path) -> str:
    path = cache / f"{ts}_{re.sub(r'[^A-Za-z0-9]+', '_', url)[-60:]}.html"
    if not path.exists():
        import requests
        for attempt in range(6):                    # the Archive throttles bursts
            try:
                r = requests.get(WAYBACK.format(ts=ts, url=url), timeout=120,
                                 headers={"User-Agent": "cotdata release-history build"})
                r.raise_for_status()
                break
            except requests.RequestException:
                if attempt == 5:
                    raise
                time.sleep(30)
        path.write_bytes(r.content)
        time.sleep(3.0)
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("latin-1")


def _text(html: str) -> str:
    html = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", html)
    for ent in ("&nbsp;", "&#160;", "\xa0", "\xc2"):
        text = text.replace(ent, " ")
    return re.sub(r"\s+", " ", text).strip()


def parse_two_column(html: str, year: int) -> list[tuple[dt.date, str]]:
    """Left (futures-only) cell of every row of the calendar table."""
    start = html.find("Futures Only")
    table = html[html.rfind("<table", 0, start):html.find("</table>", start)]
    out, last_month, rolled = [], 0, 0
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S | re.I):
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row, re.S | re.I)
        if not cells:
            continue
        cell = _text(cells[0])
        cell = re.sub(r"(?<=\d) (?=\d\b)", "", cell)      # "February 1 4" in the 2000 page
        m = re.fullmatch(rf"({_MONTH_RE}) (\d{{1,2}})(?:, (\d{{4}}))? ?(\*?)", cell)
        if not m:
            continue
        month = _MONTHS[m.group(1)]
        if m.group(3):
            yr = int(m.group(3))
        else:
            # A page ends with the first release of the next year, written without one
            # ("January 3*" closing the 1999 calendar is 2000-01-03).
            rolled += month < last_month
            last_month = month
            yr = year + rolled
        out.append((dt.date(yr, month, int(m.group(2))), m.group(4)))
    return out


def parse_long_form(html: str) -> list[tuple[dt.date, str]]:
    out = []
    for wd, mon, day, yr, star in re.findall(
            rf"(Monday|Tuesday|Wednesday|Thursday|Friday) ({_MONTH_RE}) (\d{{1,2}}),? (\d{{4}}) ?(\*?)",
            _text(html)):
        d = dt.date(int(yr), _MONTHS[mon], int(day))
        if d.strftime("%A") != wd:
            raise ValueError(f"long form: {d} is not a {wd}")
        out.append((d, star))
    return out


def parse_month_grid(html: str) -> list[tuple[dt.date, str]]:
    text = _text(html)
    lo = text.find("schedule of releases")
    hi = text.find("Delayed release date", lo)
    if lo < 0 or hi < 0:
        raise ValueError("month grid: schedule block not found")
    out, year, month = [], None, None
    for tok in re.finditer(rf"(\d{{4}}) (?:Month )?Dates|({_MONTH_RE})|(\d{{1,2}})(\*{{0,2}})",
                           text[lo:hi]):
        if tok.group(1):
            year, month = int(tok.group(1)), None
        elif tok.group(2):
            month = _MONTHS[tok.group(2)]
        elif year and month:
            out.append((dt.date(year, month, int(tok.group(3))), tok.group(4)))
    return out


def week_key(release: dt.date) -> dt.date:
    """The Tuesday a release nominally reports: the latest one at least 3 days before it."""
    d = release - dt.timedelta(days=3)
    while d.weekday() != 1:
        d -= dt.timedelta(days=1)
    return d


def build(cache: Path) -> list[dict]:
    by_week: dict[dt.date, dict] = {}
    for layout, year, ts, url in sorted(CAPTURES, key=lambda c: c[2]):
        html = fetch(ts, url, cache)
        if layout == "two_column":
            dates = parse_two_column(html, year)
        elif layout == "long_form":
            dates = parse_long_form(html)
        else:
            dates = parse_month_grid(html)
        if len(dates) < 15:
            raise ValueError(f"{ts} {url}: only {len(dates)} dates parsed")
        for d, mark in dates:
            if d.weekday() >= 5:
                raise ValueError(f"{ts}: {d} is a weekend")
            by_week[week_key(d)] = {"release_date": d.isoformat(), "marker": mark,
                                    "capture": ts, "url": url.replace(":80", "")}
    return sorted(by_week.values(), key=lambda r: r["release_date"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--cache", type=Path, required=True, help="directory for the raw pages")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    rows = build(args.cache)
    with open(args.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["release_date", "marker", "capture", "url"],
                           lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} release dates, {rows[0]['release_date']} to {rows[-1]['release_date']}"
          f" -> {args.out}")


if __name__ == "__main__":
    main()
