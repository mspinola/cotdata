"""`cotdata-vintage` / `cotdata-schedule` — capture and query the COT vintage store.

Subcommands (handoff §7, adapted to the repo's hyphenated entry-point style):

    cotdata-vintage fetch   [--year YYYY | --all] [--no-weekly]
    cotdata-vintage ingest  [--snapshot ID | --pending]
    cotdata-vintage diff    [--since DATE] [--market CODE] [--report-type T]
    cotdata-vintage asof    --as-of TIMESTAMP --report-date DATE [--market CODE]
    cotdata-schedule sync
    cotdata-schedule backfill
"""
import argparse
from collections import Counter

from . import config


# ── vintage ─────────────────────────────────────────────────────────────────
def _cmd_fetch(args) -> int:
    from . import vintage
    res = vintage.fetch(year=args.year, all_years=args.all,
                        include_weekly=not args.no_weekly,
                        include_prior_year=not args.no_prior_year)
    print(f"vintage fetch: {res['checks']} source(s) checked, "
          f"{res['new_files']} new raw file(s) retained"
          + (f", {res['failed']} FAILED." if res.get("failed") else "."))
    for rec in res["records"]:
        print(f"  {rec['report_type']:<13} {rec['source_kind']:<13} "
              f"{rec.get('report_year') or '':<6} {rec.get('expectation') or '':<22} "
              f"{rec.get('outcome') or '':<13} {rec.get('note') or 'NEW'}")
    # Deliberately NOT a non-zero exit. The wrapper aborts the whole run on a non-zero
    # fetch, so alerting here would skip the ingest that turns a restatement into readable
    # revision rows, precisely the thing you want when the tripwire fires. The alert is
    # persisted on the snapshot and re-raised by `ingest`, which is the step that can exit
    # non-zero safely because everything downstream of it has already run.
    for rec in res["tripwire_alerts"]:
        print(f"  *** TRIPWIRE {rec['report_type']} {rec.get('report_year')}: "
              f"{rec['tripwire_alert']}")
    return 0


def _snapshot_path(local_path: str):
    """Resolve a recorded raw-file path on ANY platform.

    ``local_path`` is stored relative to the store root, but it is written by whichever
    machine captured it, and the producer is Windows: the real store carries
    ``vintage\\raw\\annual_zip\\2026\\....zip``. Passed to ``Path`` on macOS or Linux that
    is a single filename containing backslashes, which does not exist, so ingest on a
    replica fails with a confusing "no such file" on a file that is plainly there.
    Normalising here rather than at write time keeps every snapshot already recorded on
    the Windows producer readable.
    """
    from pathlib import Path, PureWindowsPath
    if not local_path:
        return Path()
    raw = str(local_path)
    # An ABSOLUTE local_path means COTDATA_VINTAGE_ROOT pointed outside the store, which
    # vintage_root() calls mandatory on a mirrored replica. Blindly re-rooting it under
    # store_root() turns /Volumes/ext/vintage/... into <store>/Volumes/ext/vintage/...,
    # so every ingest raises FileNotFoundError, gets swallowed, and marks the snapshot
    # parse_status="failed", which --pending never re-selects. One run would drain the
    # entire backlog to failed with no CLI able to reset it.
    if PureWindowsPath(raw).is_absolute() or Path(raw).is_absolute():
        return Path(raw.replace("\\", "/"))
    return config.store_root().joinpath(*raw.replace("\\", "/").split("/"))


# Each report type maps to (parser, canonicaliser), called with the snapshot's recorded
# basis. Legacy is indexed by report date because that is the shape ``providers/cftc.py``
# emits; disagg and TFF keep it as a column, and the canonicalisers accept either.
#
# The basis flows differently per report, on purpose. The Legacy files say nothing about
# their basis, so the snapshot's ``combined`` (set from the URL at capture) is the only
# evidence and is passed straight in. The Disaggregated and TFF files DO say
# (``FutOnly_or_Combined``), so their canonicalisers read the file and the result is then
# checked against the snapshot: a disagreement means a URL was recorded under the wrong
# basis, and ingesting it would file combined open interest as futures-only.
def _canonicalisers():
    from . import vintage_ingest
    from .providers import cftc, cftc_cit, cftc_disagg, cftc_tff

    def legacy(path, combined):
        wide = cftc._parse_zip(path).set_index(cftc.REPORT_DATE)
        return vintage_ingest.canonicalize_legacy(wide, combined=combined)

    def _checked(canonical, combined, what):
        got = set(canonical["combined"].unique()) if not canonical.empty else set()
        if got and got != {bool(combined)}:
            raise vintage_ingest.ValidationError(
                f"{what}: the file says combined={sorted(got)} but the snapshot was "
                f"captured as combined={bool(combined)}; refusing to file one basis as the other")
        return canonical

    def disagg(path, combined):
        return _checked(vintage_ingest.canonicalize_disagg(cftc_disagg._parse_zip(path)),
                        combined, "disaggregated")

    def tff(path, combined):
        return _checked(vintage_ingest.canonicalize_tff(cftc_tff._parse_zip(path)),
                        combined, "tff")

    def supplemental(path, combined):
        return vintage_ingest.canonicalize_supplemental(cftc_cit._parse_zip(path))

    return {"legacy": legacy, "disaggregated": disagg, "tff": tff,
            "supplemental": supplemental}


def _cmd_ingest(args) -> int:
    from . import vintage, vintage_ingest

    snaps = vintage.read_snapshots()
    if args.snapshot:
        snaps = [s for s in snaps if s.get("snapshot_id") == args.snapshot]
    elif args.retry:
        # The ONLY route back from the two terminal states, since --pending selects
        # neither and nothing else ever writes the field back:
        #
        #   failed   the parse raised. Retry after fixing the cause. Two separate defects
        #            have driven whole backlogs here (a stale lock, and a path that would
        #            not resolve), each time with no command able to recover them.
        #   skipped  no canonicaliser existed for that report type at ingest time. This is
        #            the one that matters going forward: the design notes promise that
        #            adding a canonicaliser later just means re-marking these pending and
        #            re-running, and until now there was no way to do the re-marking. The
        #            weekly static is the live case, because every retained copy of it is
        #            skipped and would be stranded the day it gets a canonicaliser.
        #
        # Raw bytes are retained in both states, so a retry is always safe. Re-skipping is
        # harmless and quiet: a source that still has no canonicaliser simply drains again.
        stuck = [x for x in snaps if x.get("parse_status") in ("failed", "skipped")]
        by_state = Counter(x.get("parse_status") for x in stuck)
        for s_ in stuck:
            vintage.update_snapshot(s_["snapshot_id"], parse_status="pending",
                                    parse_error=None)
        snaps = [x for x in vintage.read_snapshots()
                 if x.get("parse_status") == "pending"]
        detail = ", ".join(f"{n} {state}" for state, n in sorted(by_state.items()))
        print(f"vintage ingest: reset {len(stuck)} snapshot(s) to pending"
              + (f" ({detail})." if detail else "."))
    elif not args.all_snapshots:
        # Default to pending even with no flag. A bare `ingest` used to select EVERY
        # snapshot ever recorded and re-ingest each one, which is not a no-op: replaying
        # an older snapshot after a revision writes the superseded value back with a
        # NEWER observed_at, emitting a reversed revision (35 -> 30) followed by a
        # re-revision (30 -> 35), and inflating age_days on both. revisions/ is the
        # primary artifact here and age_days is what tells a consumer whether a
        # restatement reached into its calibration window, so forging either is worse
        # than doing nothing. --all-snapshots still allows a deliberate full replay.
        snaps = [s for s in snaps if s.get("parse_status") == "pending"]
    canon = _canonicalisers()
    total_obs = total_rev = n_failed = 0
    for s in snaps:
        fn = canon.get(s.get("report_type"))
        if fn is None or s.get("source_kind") != "annual_zip":
            # No canonicaliser for this source. Today that is only the weekly static,
            # whose 129 positional columns are a genuinely larger job than the annual
            # zips. Mark it SKIPPED rather than leaving it pending: a snapshot that never
            # drains is re-selected by --pending on every future run, and if it ever
            # carried restatement_suspect the alert below would re-fire forever, which is
            # how an alert gets ignored. Raw bytes are retained, so adding a canonicaliser
            # later just means re-marking these pending and re-running: nothing is lost.
            vintage.update_snapshot(
                s["snapshot_id"], parse_status="skipped",
                parse_error=f"no canonicaliser for {s.get('report_type')}/"
                            f"{s.get('source_kind')} yet")
            continue
        path = _snapshot_path(s["local_path"])
        try:
            # Snapshots recorded before the basis was captured have no ``combined`` key.
            # Every one of them was a futures-only fetch, or the Supplemental, whose
            # canonicaliser asserts its own basis and ignores the argument.
            canonical = fn(path, bool(s.get("combined", False)))
            # observed_at is the snapshot's OWN retrieval time, not the clock at ingest.
            # "When did we observe this value" is a property of the capture, so a late or
            # repeated ingest of retained bytes must not move it: doing so would let a
            # replay of an old snapshot outrank the newer one in the point-in-time read
            # and hand back the pre-revision value for a timestamp after the revision.
            res = vintage_ingest.ingest_canonical(
                canonical, snapshot_id=s["snapshot_id"],
                observed_at=s.get("retrieved_at") or None)
            vintage.update_snapshot(s["snapshot_id"], parse_status="ok", parse_error=None)
            total_obs += res["observations"]
            total_rev += res["revisions"]
            print(f"  {s['snapshot_id']}: +{res['observations']} obs, +{res['revisions']} rev")
        except Exception as e:  # noqa: BLE001 — record the failure, don't abort the batch
            vintage.update_snapshot(s["snapshot_id"], parse_status="failed", parse_error=str(e))
            n_failed += 1
            print(f"  {s['snapshot_id']}: FAILED: {e}")
    print(f"vintage ingest: {total_obs} new observation(s), {total_rev} revision(s)"
          + (f", {n_failed} FAILED." if n_failed else "."))

    # Surface revisions rather than only recording them. A scheduled run's stdout goes
    # nowhere, so a silent exit-0 after detecting a retroactive restatement would defeat
    # the point of the subsystem. Anything noteworthy exits non-zero, which Task Scheduler
    # and cron both report as a failed run, and prints the detail for the log.
    # Scoped to the snapshots THIS run processed, not to every snapshot ever recorded.
    # A store-wide scan would keep firing on every subsequent run once a single
    # restatement had been seen, and an alert that never clears is one that gets ignored.
    suspects = [s for s in snaps if s.get("restatement_suspect")]
    # Tripwire alerts overlap with `suspects` on the content-changed case and add the
    # "detector went blind" case, which has no changed sha and so no suspect flag. Both
    # need the same exit path: this is the only step that can exit non-zero without
    # skipping downstream work.
    alerts = [s for s in snaps if s.get("tripwire_alert")]
    if not (total_rev or suspects or alerts or n_failed):
        return 0

    # ONE exit describing everything noteworthy. A parse failure and a restatement suspect
    # in the same run are two separate things the operator needs, and an earlier draft
    # raised on the failure first, which silently swallowed the suspect: the more serious
    # of the two, reported by the less serious one arriving first.
    _report_revisions(total_rev, suspects, alerts)
    parts = []
    if total_rev or suspects or alerts:
        parts.append(f"{total_rev} revision(s)")
    if suspects:
        parts.append(f"{len(suspects)} closed-year restatement suspect(s)")
    if alerts:
        parts.append(f"{len(alerts)} frozen-year tripwire alert(s)")
    # A run where every snapshot failed to parse used to exit 0, because non-zero was
    # reserved for revisions. On an unattended producer that reports success to Task
    # Scheduler while the store gains nothing, and 'failed' is terminal, so it was a silent
    # data-loss route rather than a cosmetic one.
    if n_failed:
        parts.append(f"{n_failed} snapshot(s) FAILED to parse (raw bytes retained, so "
                     f"nothing is lost: fix the cause and re-run with "
                     f"'cotdata-vintage ingest --retry', which is the only way back "
                     f"since 'failed' is not 'pending')")
    raise SystemExit(
        "cotdata-vintage: " + "; ".join(parts)
        + ". Review with 'cotdata-vintage diff'. Non-zero so a scheduler surfaces this; "
          "any data shown above IS committed, so this is a notification, not a rollback.")


def _report_revisions(total_rev: int, suspects: list, alerts: list = ()) -> None:
    from . import vintage_ingest
    if alerts:
        print("\n*** FROZEN-YEAR TRIPWIRE ***")
        for s in alerts[-5:]:
            print(f"    {s.get('report_type')} {s.get('report_year')} "
                  f"[{s.get('expectation')} -> {s.get('outcome')}] at {s.get('retrieved_at')}")
            print(f"      {s.get('tripwire_alert')}")
    if suspects:
        print("\n*** CLOSED-YEAR RESTATEMENT SUSPECT ***")
        for s in suspects[-5:]:
            print(f"    {s.get('report_type')} {s.get('report_year')} "
                  f"changed content at {s.get('retrieved_at')}")
        print("    A closed year should be frozen. This is the retroactive-restatement")
        print("    signature the vintage store exists to detect.")
    if not total_rev:
        return
    rev = vintage_ingest.read_revisions()
    if rev.empty:
        return
    recent = rev.sort_values("detected_at").tail(20)
    print(f"\n{len(rev)} revision row(s) recorded; most recent:")
    cols = ["report_date", "market_code", "category", "field", "old_value",
            "new_value", "age_days"]
    print(recent[[c for c in cols if c in recent.columns]].to_string(index=False))
    deep = recent[recent["age_days"] > 30] if "age_days" in recent.columns else None
    if deep is not None and not deep.empty:
        print(f"\n{len(deep)} of these reach back more than 30 days — revisions inside the")
        print("calibration window rewrite the baseline every historical reading used.")


def _cmd_diff(args) -> int:
    from . import vintage_ingest
    rev = vintage_ingest.read_revisions()
    if rev.empty:
        print("vintage diff: no revisions recorded yet.")
        return 0
    if args.since:
        import pandas as pd
        rev = rev[rev["detected_at"] >= pd.Timestamp(args.since)]
    if args.market:
        rev = rev[rev["market_code"] == args.market]
    if args.report_type:
        rev = rev[rev["report_type"] == args.report_type]
    print(f"vintage diff: {len(rev)} revision row(s).")
    cols = ["report_date", "market_code", "category", "field", "old_value",
            "new_value", "age_days"]
    with __import__("pandas").option_context("display.max_rows", 50):
        print(rev[cols].to_string(index=False))
    return 0


def _cmd_asof(args) -> int:
    from . import vintage_ingest
    df = vintage_ingest.asof(args.as_of, report_date=args.report_date, market_code=args.market)
    print(f"vintage asof {args.as_of}: {len(df)} row(s) known at that time.")
    if not df.empty:
        cols = ["report_date", "market_code", "category", "long_contracts",
                "short_contracts", "open_interest", "observed_at", "snapshot_id"]
        print(df[cols].to_string(index=False))
    return 0


def _cmd_coverage(args) -> int:
    from . import vintage_ingest

    # Derive BEFORE writing. Writing first meant that pointing COTDATA_STORE at the wrong
    # root truncated a perfectly good artifact to empty and then printed "nothing ingested
    # yet" — destroying the thing it was asked to report on.
    # The flag is tri-state underneath: absent means the report's NATURAL basis (so the
    # Supplemental, combined-only, keeps working with no flag), present means combined.
    combined = True if args.combined else None
    basis = " (combined)" if combined else ""
    cov = vintage_ingest.derive_coverage(args.report_type, combined=combined)
    if cov.empty:
        print(f"coverage: no {args.report_type}{basis} observations ingested yet, so nothing "
              f"to emit (the existing artifact, if any, is left alone). Run "
              f"'cotdata-vintage fetch' then 'cotdata-vintage ingest' first.")
        return 0
    path, cov = vintage_ingest.write_coverage(args.report_type, combined=combined)
    print(f"coverage: {args.report_type}{basis} -> {path}")
    per_year = cov.groupby("report_year")["market_code"].nunique()
    lo, hi = int(per_year.min()), int(per_year.max())
    print(f"  {len(cov)} (year, market) pairs across {len(per_year)} report year(s); "
          f"{lo}-{hi} markets per year.")
    changes = vintage_ingest.coverage_changes(cov)
    if not changes:
        print("  covered set is constant across the ingested history.")
    else:
        events = [c for c in changes if c["change"] != "gap"]
        gaps = [c for c in changes if c["change"] == "gap"]
        if events:
            print(f"  {len(events)} entry/exit event(s) — each one breaks any statistic "
                  f"pooled across the universe:")
            for c in events:
                print(f"    {c['report_year']}  {c['change'].upper():<5} "
                      f"{c['market_code']}  {c['market_name']}")
        for c in gaps:
            print(f"    {c['report_year']}  GAP    {c['market_name']}")
    if args.detail:
        print()
        print(cov.to_string(index=False))
    return 0


def _cmd_zero_sum(args) -> int:
    """The schema check that was the first half of `flow`.

    `flow` also printed a decomposition, which has moved to `crowdmon.futures.flow` (it was
    the same function there, hard-wired to one corner of its parameters). What is left is
    cotdata's own claim about its own parse, so the subcommand is named for that instead of
    keeping a name that would now be a lie.
    """
    from . import vintage_flow

    if args.source == "current":
        canonical = vintage_flow.from_current_store(args.market)
        print(f"zero-sum: {args.market} from the CURRENT-STATE store. NOT point-in-time. "
              f"Revisions are already applied, so this is for looking at history and "
              f"validating the schema, never for evaluating a rule.")
    else:
        canonical = vintage_flow.from_vintage(as_of=args.as_of, market_code=args.market)
        if canonical.empty:
            print("zero-sum: no vintage observations yet. The vintage series begins at "
                  "first capture; use --source current for history.")
            return 0

    z = vintage_flow.zero_sum_check(canonical)
    unbalanced = int((~z["balanced"]).sum())
    outside = int((~z["within_tolerance"]).sum())
    print(f"  {len(z) - unbalanced}/{len(z)} weeks balanced exactly"
          + (f"  *** {unbalanced} UNBALANCED ***" if unbalanced else ""))
    print(f"  {len(z) - outside}/{len(z)} within CFTC's own rounding tolerance"
          + (f"  *** {outside} OUTSIDE ***" if outside else ""))

    # Not a weekly interval is a real finding about the series, so it is reported here
    # rather than lost with the decomposition: COT was FORTNIGHTLY before 1992-10-13, and
    # holidays shift the rest. A consumer differencing these rows must handle it.
    dates = z["report_date"].sort_values().drop_duplicates()
    gaps = dates.diff().dt.days.dropna()
    off = gaps[gaps != 7]
    if len(off):
        print(f"  {len(off)} of {len(gaps)} intervals are not 7 days "
              f"(min {int(off.min())}, max {int(off.max())}). Those are not weekly "
              f"changes and are not comparable to one.")

    cols = ["report_date", "long_total", "short_total", "spread_total",
            "open_interest", "imbalance", "oi_gap", "balanced"]
    print()
    print(z.tail(args.last)[cols].to_string(index=False))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="cotdata-vintage",
        description="Capture and query the COT vintage (as-published) store.")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="Capture raw CFTC files into the immutable landing zone.")
    f.add_argument("--year", type=int, default=None, help="Report year (default: current).")
    f.add_argument("--all", action="store_true", help="Every year 1986→present (cold-start).")
    f.add_argument("--no-weekly", action="store_true", help="Skip the current-week static.")
    f.add_argument("--no-prior-year", action="store_true", dest="no_prior_year",
                   help="Skip the prior year, disabling the frozen-year restatement "
                        "tripwire. Saves one ~7 MB weekly transfer and nothing on disk.")
    f.set_defaults(func=_cmd_fetch)

    ing = sub.add_parser("ingest", help="Parse retained raw files into change-only observations.")
    g = ing.add_mutually_exclusive_group()
    g.add_argument("--snapshot", default=None, help="Ingest one snapshot id.")
    g.add_argument("--pending", action="store_true",
                   help="Ingest all parse_status=pending. This is also the default.")
    # --retry-failed kept as an alias: it shipped earlier the same day under that name,
    # and the widened behaviour is a superset, so nothing anyone already wrote breaks.
    g.add_argument("--retry", "--retry-failed", action="store_true", dest="retry",
                   help="Reset snapshots stuck in parse_status=failed OR =skipped back to "
                        "pending and re-ingest them. The only way back from either: "
                        "--pending selects neither. Use after fixing a parse failure, or "
                        "after adding a canonicaliser for a report type that was skipped.")
    g.add_argument("--all-snapshots", action="store_true", dest="all_snapshots",
                   help="Replay EVERY recorded snapshot, including already-ingested ones. "
                        "Only for rebuilding a store from retained raw bytes.")
    ing.set_defaults(func=_cmd_ingest)

    d = sub.add_parser("diff", help="Show recorded field-level revisions.")
    d.add_argument("--since", default=None, help="Only revisions detected on/after DATE.")
    d.add_argument("--market", default=None, help="Filter by CFTC market code.")
    d.add_argument("--report-type", default=None, dest="report_type")
    d.set_defaults(func=_cmd_diff)

    a = sub.add_parser("asof", help="Reconstruct the dataset as known at a past timestamp.")
    a.add_argument("--as-of", required=True, dest="as_of", help="Point-in-time timestamp.")
    a.add_argument("--report-date", default=None, dest="report_date")
    a.add_argument("--market", default=None)
    a.set_defaults(func=_cmd_asof)

    cvg = sub.add_parser("coverage",
                         help="Emit which markets a report actually covers, per year, "
                              "derived from the ingested observations.")
    cvg.add_argument("--report-type", default="supplemental", dest="report_type",
                     choices=("legacy", "disaggregated", "tff", "supplemental"),
                     help="Default 'supplemental', the one report whose covered set has "
                          "changed (Soybean Meal entered in 2013, 12 markets -> 13).")
    cvg.add_argument("--combined", action="store_true",
                     help="Cover the futures-and-options COMBINED series of legacy/"
                          "disaggregated/tff instead of futures-only. Ignored for "
                          "supplemental, which is combined-only.")
    cvg.add_argument("--detail", action="store_true",
                     help="Print the full per-(year, market) table, not just entries "
                          "and exits.")
    cvg.set_defaults(func=_cmd_coverage)

    zs = sub.add_parser("zero-sum",
                        help="Check the long/short/open-interest identity per market-week.")
    zs.add_argument("--market", required=True, help="CFTC market code, e.g. 088691.")
    zs.add_argument("--source", choices=("vintage", "current"), default="vintage",
                    help="'vintage' is point-in-time and starts at first capture; "
                         "'current' reads the existing store back to 1986 but has "
                         "revisions already applied, so it is NOT point-in-time.")
    zs.add_argument("--as-of", default=None, dest="as_of",
                    help="Point-in-time timestamp (vintage source only).")
    zs.add_argument("--last", type=int, default=20, help="Rows to print (default 20).")
    zs.set_defaults(func=_cmd_zero_sum)

    args = p.parse_args(argv)
    config.store_root()  # fail fast if COTDATA_STORE unset
    return args.func(args)


# ── schedule ────────────────────────────────────────────────────────────────
def _cmd_sched_sync(args) -> int:
    from . import vintage_schedule
    cal = vintage_schedule.sync_release_schedule()
    print(f"schedule sync: {cal['scheduled']} release date(s) from the published "
          f"calendar ({cal['holiday_delayed']} holiday-delayed).")
    res = vintage_schedule.sync()
    print(f"schedule sync: {res['announcements']} announcement row(s) scraped.")
    # Separate from the scrape above on purpose. That one is a best-effort corpus for a
    # human to read; this one produces dates the store will treat as published fact, so it
    # is allowed to fail the command rather than degrade quietly.
    ann = vintage_schedule.sync_announced()
    print(f"schedule sync: {ann['announced']} republished release date(s) from special "
          f"announcements ({ann['earliest']} to {ann['latest']}).")
    print("run 'cotdata-schedule backfill' to apply them to stored observations.")
    return 0


def _cmd_sched_published(args) -> int:
    from . import vintage_schedule
    res = vintage_schedule.sync_published()
    print(f"schedule published: {res['published']} week(s) resolved from retained "
          f"weekly-static Last-Modified headers (true publication timestamps).")
    return 0


def _cmd_sched_backfill(args) -> int:
    from . import vintage_schedule
    counts = vintage_schedule.backfill()
    total = sum(counts.values())
    print(f"schedule backfill: resolved release_date for {total} observation row(s):")
    for src in vintage_schedule.PRECEDENCE:
        if counts.get(src):
            print(f"  {src:<10} {counts[src]}")
    return 0


def _cmd_sched_lookup(args) -> int:
    import pandas as pd

    from . import release_dates
    table = release_dates.release_dates(args.report_date,
                                        schedule=False if args.packaged_only else None)
    for rd, row in table.iterrows():
        rel = "-" if pd.isna(row["release_date"]) else f"{row['release_date']:%Y-%m-%d}"
        print(f"{rd:%Y-%m-%d}  {rel:<10}  {row['source']:<9}  {row['note']}")
    return 0


def main_schedule(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="cotdata-schedule",
        description="Sync the CFTC release schedule / announcements and backfill release_date.")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sync", help="Scrape Special Announcements into the store.")
    s.set_defaults(func=_cmd_sched_sync)
    pub = sub.add_parser("published",
                         help="Derive true publication dates from retained weekly statics.")
    pub.set_defaults(func=_cmd_sched_published)
    b = sub.add_parser("backfill", help="Resolve release_date/source across all observations.")
    b.set_defaults(func=_cmd_sched_backfill)
    lk = sub.add_parser(
        "lookup", help="Release date and its provenance for one or more report dates.",
        description="When each report was released, and how that is known. Works with no "
                    "store: the 1992-2025 history ships with the package. With a store, its "
                    "release table is consulted first.")
    lk.add_argument("report_date", nargs="+", help="Report (as-of) date, YYYY-MM-DD.")
    lk.add_argument("--packaged-only", action="store_true",
                    help="Ignore the store's release table.")
    lk.set_defaults(func=_cmd_sched_lookup, needs_store=False)
    args = p.parse_args(argv)
    if getattr(args, "needs_store", True):
        config.store_root()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
