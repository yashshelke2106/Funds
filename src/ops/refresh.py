"""The monthly routine in one command:  python run_pipeline.py --release 2026-11 refresh

  1. start    create releases/2026-11.toml if it is not there: pin today's AMFI file, find the survivorship snapshot
  2. fetch    fund list, NAV history and TER pages; only what is missing or was cached too early
  3. file     what is waiting in data/inbox
  4. status   stop here, listing what is missing, if anything is
  5. build    every step, then the release gates

Run it as often as you like: each part keeps what it already has, a release file is never overwritten, and a failed fetch
does not stop the parts after it. Publishing is a separate step, on purpose.
The network calls are the three fetch_* functions here plus src.ingest.nav and src.ingest.ter_api. Tests replace them.
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from src import config
from src.ingest import amfi, benchmark, nav, ter_api, universe
from src.ops import inbox, release, status


def fetch_navall() -> str:
    return amfi._get(config.AMFI_NAVALL_URL)


def fetch_history(d: date) -> str:
    return amfi._get(config.AMFI_HISTORY_URL.format(d=d.strftime("%d-%b-%Y")))


def fetch_ter_again(request: tuple[int, str, int]) -> None:
    mf, month, cat = request
    ter_api.fetch_amc_month(mf, month, strcat=cat, refresh=True)


# ---- 1. start a release --------------------------------------------------------------------------------------------
def keep(name: str, text: str) -> Path:
    """Save an AMFI file exactly as received. A file already on disk is never replaced: a release may be pinned to it."""
    path = config.RAW_AMFI / name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    return path


def archive_navall() -> tuple[Path, pd.DataFrame]:
    """Today's NAVAll file, saved under the latest NAV date inside it."""
    text = fetch_navall()
    rows = amfi.parse_amfi_text(text, "navall")
    return keep(f"NAVAll_{max(rows.nav_date)}.txt", text), rows


def large_cap_dates(rows: pd.DataFrame) -> pd.Series:
    return rows.nav_date[rows.category == universe.LARGE_CAP]


def first_large_cap_day(start: date) -> date:
    """First day from `start` on which AMFI's history report has large-cap NAVs; the report is saved. A Sunday does not
    count: liquid funds have a NAV then, large-cap funds do not, and an empty list would look like a wave of launches."""
    for i in range(release.SNAPSHOT_SLACK_DAYS + 1):
        d = start + timedelta(days=i)
        text = fetch_history(d)
        try:
            rows = amfi.parse_amfi_text(text, "history")
        except amfi.FormatChangedError as e:
            if "no data rows" in str(e):
                continue                        # a day without any NAV
            raise
        if (large_cap_dates(rows) == d).any():
            keep(f"NAVHistory_{d}.txt", text)
            return d
    raise release.ReleaseError(f"AMFI has no large-cap NAVs in the {release.SNAPSHOT_SLACK_DAYS} days from {start}")


def start(name: str) -> Path:
    """Write releases/<name>.toml with the window lengths of the newest release. The file comes last, so it never points
    to a snapshot that is not on disk."""
    release.check_name(name)
    new = replace(release.current(config.RELEASES), as_of=name)
    path, rows = archive_navall()
    dates = large_cap_dates(rows)
    if dates.empty:
        raise release.ReleaseError(f"AMFI's file has no funds under '{universe.LARGE_CAP}': the category may have been renamed. "
                                   "Compare the headings in data/raw/amfi with LARGE_CAP in src/ingest/universe.py")
    latest = max(dates)
    if latest < new.window_end:
        raise release.ReleaseError(f"release {name} cannot start yet: AMFI's latest large-cap NAVs are dated {latest} and the "
                                   f"month ends {new.window_end}. Fund houses publish portfolios by the 10th of the next month")
    pinned = date.fromisoformat(path.stem.removeprefix("NAVAll_"))
    snapshot = first_large_cap_day(new.window_start)
    return release.save(replace(new, navall_snapshot=pinned, survivorship_snapshot=snapshot), config.RELEASES)


# ---- 2 to 5 ---------------------------------------------------------------------------------------------------------
def fund_list() -> None:
    universe.run(amfi.navall_snapshot(), config.RAW_AMFI / f"NAVHistory_{config.SURVIVORSHIP_SNAPSHOT_DATE}.txt")


def ter_pages() -> None:
    sm = pd.read_csv(config.REFERENCE / "scheme_map.csv")
    missing, again = status.ter_gaps(sm)
    for r in again:
        fetch_ter_again(r)
    if missing and ter_api.fetch_window():
        raise RuntimeError("some TER pages could not be fetched; run the same command again")


def attempt[T](what: str, fn: Callable[[], T]) -> T | None:
    """One part of the refresh. Its failure is shown and the rest goes on; status then lists what is still missing."""
    print(f"\n=== {what} ===", flush=True)
    try:
        return fn()
    except (RuntimeError, OSError, ValueError) as e:
        print(f"{what} did not finish: {e}")
        return None


def run(build: Callable[[], int]) -> int:
    """`build` runs every build step and the gates; it is only called when nothing is missing."""
    attempt("fund list", fund_list)
    attempt("NAV history", nav.run)
    attempt("TER", ter_pages)
    left = set(attempt("inbox", inbox.process) or {}) & inbox.UNRESOLVED
    attempt("benchmark fund", benchmark.run)    # the new window can choose another index fund, whose files are then needed
    print("\n=== status ===", flush=True)
    if status.run():
        print(f"\nNot built: data is missing. When you have it, run the same command again: {status.REFRESH}")
        return 1
    if left:
        print("\nNot built: data/inbox holds a file that would change the result (see === inbox === above). Follow its line, or "
              f"move the file out of data/inbox. Then run the same command again: {status.REFRESH}")
        return 1
    rc = build()
    if rc == 0:
        print(f"release {config.RELEASE} is ready. Publish it with: {status.COMMAND} publish")
    return rc


if __name__ == "__main__":                      # called by run_pipeline.py on the newest existing release
    try:
        print(f"started release {sys.argv[1]}: {start(sys.argv[1])}")
    except RuntimeError as e:
        sys.exit(f"release {sys.argv[1]} was not started: {e}")
