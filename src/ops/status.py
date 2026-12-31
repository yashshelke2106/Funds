"""What a release still needs, and the next action for each gap:  python run_pipeline.py [--release YYYY-MM] status

One line per source, then numbered actions. Exit code 0 when everything is on disk, 1 when something is missing. It only
reads: nothing is downloaded, moved or changed. It judges files by their contents, like the inbox and the build do.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

from src import config
from src.ingest import benchmark, nav, ter_api
from src.ops import filed, scope
from src.ops.gates import TER_FILL_DAYS, few, last_trading_day
from src.ops.scope import is_true

TRI_MAX_GAP_DAYS = 7            # longest holiday break the TRI reader accepts (D-015)
TRI_START_SLACK_DAYS = 5
COMMAND = f"python run_pipeline.py --release {config.RELEASE}"
REFRESH = f"{COMMAND} refresh"


@dataclass
class Check:
    source: str
    have: str
    todo: list[str] = field(default_factory=list)       # exact next actions; empty means complete


def month_name(m: str) -> str:
    return pd.Period(m, "M").strftime("%b-%Y")


def amfi_snapshots() -> Check:
    navall = config.RAW_AMFI / f"NAVAll_{config.NAVALL_SNAPSHOT_DATE}.txt"
    history = config.RAW_AMFI / f"NAVHistory_{config.SURVIVORSHIP_SNAPSHOT_DATE}.txt"
    todo = []
    if not navall.exists():
        todo.append(f"Restore data/raw/amfi/{navall.name} from a backup. AMFI only serves today's file, so it cannot be "
                    f"downloaded again. If this release was never published, delete releases/{config.RELEASE}.toml and "
                    f"start it afresh: {REFRESH}")
    if not history.exists():
        todo.append(f"Download AMFI's report for {config.SURVIVORSHIP_SNAPSHOT_DATE}: {REFRESH}")
    return Check("AMFI snapshots", f"NAVAll {config.NAVALL_SNAPSHOT_DATE}, history {config.SURVIVORSHIP_SNAPSHOT_DATE}", todo)


def fund_list(scheme_map: pd.DataFrame) -> Check:
    want, built = f"NAVAll_{config.NAVALL_SNAPSHOT_DATE}.txt", sorted(set(scheme_map.source_file))
    todo = [] if built == [want] else [f"Rebuild the fund list from {want} (it comes from {', '.join(built)}): {REFRESH}"]
    return Check("fund list", f"{len(scheme_map)} funds, from {', '.join(built)}", todo)


def nav_history(codes: list[int], cutoff: dict[int, date], scheme_map: pd.DataFrame) -> Check:
    late = nav.behind(cutoff)
    todo = []
    if late:
        todo = [f"Fetch NAV history for {len(late)} scheme(s): {REFRESH}\n     {nav.describe(late, cutoff, scheme_map)}"]
    return Check("NAV history", f"{len(codes) - len(late)} of {len(codes)} schemes are up to date", todo)


def portfolios(have: pd.DataFrame, needed: pd.DataFrame, months: list[str]) -> Check:
    """`have` is filed.table(). Missing fund-months are listed by fund house, in the form AMFI's directory uses."""
    good = have[[not p for p in have.problems]]
    present = set(zip(good.fund_id, good.month))
    todo, lines = [], []
    for amc, g in needed.groupby("amc"):
        by_months: dict[tuple, list[str]] = {}
        for r in g.itertuples():
            gap = tuple(m for m in months if (r.fund_id, m) not in present)
            if gap:
                by_months.setdefault(gap, []).append(r.scheme_name)
        lines += [f"     {amc}: {', '.join(map(month_name, gap))}  ({'; '.join(s)})" for gap, s in by_months.items()]
    if lines:
        due = (pd.Period(config.RELEASE, "M") + 1).start_time + pd.Timedelta(days=9)        # SEBI: by the 10th (D-009)
        todo.append("Download the month-end portfolio files listed here. Open AMFI's directory, choose 'Monthly Portfolio "
                    f"Disclosure', then click the fund house:\n     {config.AMFI_PORTFOLIO_PAGE}\n"
                    f"     Save the files in data/inbox under any name and run: {COMMAND} inbox\n"
                    f"     ({month_name(config.RELEASE)} files are due by {due:%d-%b-%Y}.)\n" + "\n".join(lines))
    in_window = good[good.month.isin(months)]
    for (fund, month), g in in_window.groupby(["fund_id", "month"]):
        if len(g) > 1:
            files = " and ".join(p.relative_to(config.ROOT).as_posix() for p in g.path)
            todo.append(f"Two files are filed for {fund} {month}, which stops the build. Move the wrong one to "
                        f"data/raw/_archive: {files}")
    for r in have[[bool(p) for p in have.problems]].drop_duplicates("path").itertuples():
        todo.append(f"Replace or archive {r.path.relative_to(config.ROOT).as_posix()}: {'; '.join(r.problems)}")
    want = {(f, m) for f in needed.fund_id for m in months}
    return Check("portfolio files", f"{len(want & present)} of {len(want)} fund-months "
                                    f"({len(needed)} funds, {month_name(months[0])} to {month_name(months[-1])})", todo)


def tri_gaps(dates: list[date], start: date, end: date) -> list[tuple[date, date]]:
    """Date ranges with no TRI, ready to type into the download form. `end` is the last day that must be there."""
    if not dates:
        return [(start, config.WINDOW_END)]
    d = sorted(dates)
    gaps = [(start, d[0] - timedelta(days=1))] if (d[0] - start).days > TRI_START_SLACK_DAYS else []
    gaps += [(a + timedelta(days=1), b - timedelta(days=1)) for a, b in zip(d, d[1:]) if (b - a).days > TRI_MAX_GAP_DAYS]
    return gaps + ([(d[-1] + timedelta(days=1), config.WINDOW_END)] if d[-1] < end else [])


def one_year_parts(first: date, last: date) -> list[tuple[date, date]]:
    """niftyindices.com gives at most one year per download."""
    out = []
    while first <= last:
        stop = min(last, (pd.Timestamp(first) + pd.DateOffset(years=1) - pd.Timedelta(days=1)).date())
        out.append((first, stop))
        first = stop + timedelta(days=1)
    return out


def tri(end: date) -> Check:
    files = sorted(config.RAW_BENCHMARK.glob("*.csv"))
    try:
        dates = list(benchmark.combine([benchmark.parse_tri_file(p) for p in files]).date) if files else []
    except benchmark.BenchmarkFormatError as e:
        return Check("Nifty 100 TRI", "a filed CSV cannot be used", [f"Fix data/raw/benchmark: {e}"])
    parts = [p for a, b in tri_gaps(dates, config.NAV_START, end) for p in one_year_parts(a, b)]
    todo = [f"Download from niftyindices.com > Historical Data > Total Returns Index (not the price index) > NIFTY 100: "
            f"{a:%d-%b-%Y} to {b:%d-%b-%Y}. Save the CSV in data/inbox and run: {COMMAND} inbox" for a, b in parts]
    return Check("Nifty 100 TRI", f"{len(dates)} days, {min(dates)} to {max(dates)}" if dates else "none", todo)


def ter_gaps(scheme_map: pd.DataFrame) -> tuple[list[tuple], list[tuple]]:
    """(requests never fetched, requests to fetch again). A month cached before AMFI had all of it would otherwise be
    reused for ever: it shows as rows that stop more than 3 days before the month's end, or a page count that is off."""
    mf_list = config.RAW_TER_API / "populate-mf.json"
    if not mf_list.exists():
        return [("AMC list", "", "")], []
    ids = ter_api.resolve_amcs(scheme_map.amc, json.loads(mf_list.read_text(encoding="utf-8")))
    missing, again, last = [], set(), {}
    requests = ter_api.plan_requests(scheme_map, ids, ter_api.window_months())
    for mf, month, cat in requests:
        pages = [json.loads(p.read_text(encoding="utf-8"))
                 for p in sorted((config.RAW_TER_API / f"mf_{mf}" / month / f"cat_{cat}").glob("p*.json"))]
        if not pages:
            missing.append((mf, month, cat))
            continue
        m, rows = ter_api.meta(pages[0]), [r for p in pages for r in p[ter_api.rows_key(p)]]
        if len(pages) != max(int(m["pageCount"]), 1) or len(rows) != int(m["total"]):
            again.add((mf, month))
        last[mf, month] = max([last.get((mf, month), "")] + [str(r["TER_Date"])[:10] for r in rows])
    for (mf, month), day in last.items():
        need = pd.Period(month, "M").end_time.normalize() - pd.Timedelta(days=TER_FILL_DAYS)
        before = str(pd.Period(month, "M") - 1)
        if pd.Timestamp(day) < need if day else last.get((mf, before)):      # no rows is normal only before a launch
            again.add((mf, month))
    return missing, [r for r in requests if r[:2] in again and r not in missing]


def ter(scheme_map: pd.DataFrame) -> Check:
    missing, again = ter_gaps(scheme_map)
    todo = []
    if missing or again:
        months = few([month_name(m) for m in sorted({m for _, m, _ in missing + again if m})] or ["every month"])
        todo.append(f"Fetch TER for {months}: {len(missing)} request(s) never made, {len(again)} made before the month was "
                    f"complete: {REFRESH}")
    if not any(config.RAW_TER.glob("*.xlsx")):
        todo.append("Download one TER export (Excel) from https://www.amfiindia.com/ter-of-mf-schemes and save it in data/inbox: "
                    "it links AMFI's scheme codes to the funds")
    return Check("TER", "all months cached" if not todo else "incomplete", todo)


def average_aum() -> Check:
    p = config.RAW / "aum" / "average-aum.xlsx"
    return Check("average assets", "Jan-Mar 2026 (AMFI)", [] if p.exists() else [
        "Save AMFI's 'Average AUM' scheme-wise Excel for Jan-Mar 2026 as data/raw/aum/average-aum.xlsx"])


def checks() -> list[Check]:
    first = amfi_snapshots()
    if first.todo:
        return [first]                          # the fund list and every later check are read from these files
    sm = pd.read_csv(config.REFERENCE / "scheme_map.csv")
    uni = pd.read_csv(config.REFERENCE / "universe.csv")
    codes = sorted(set(sm.direct_code) | set(sm.regular_code))
    cutoff = nav.cutoffs(codes)
    navs = nav_history(codes, cutoff, sm)
    end = config.WINDOW_END - timedelta(days=TRI_START_SLACK_DAYS)
    if not navs.todo:                           # the NAVs show which day the market last traded
        held = set(uni.direct_code[is_true(uni.eligible)])
        frames = [nav.parse_mfapi(nav.fetch_one(c), c)[1] for c in sorted(held)]
        end = last_trading_day(pd.concat(frames), held).date()
    return [first, fund_list(sm), navs, portfolios(filed.table(), scope.needed_funds(), scope.months()), tri(end), ter(sm),
            average_aum()]


def run() -> int:
    found = checks()
    print(f"release {config.RELEASE}, checked {datetime.now().astimezone():%d-%b-%Y}: "
          f"returns {config.WINDOW_START:%b-%Y} to {config.WINDOW_END:%b-%Y}, "
          f"portfolios {config.HOLDINGS_START:%b-%Y} to {config.WINDOW_END:%b-%Y}")
    for c in found:
        print(f"  {'GAP' if c.todo else 'ok':<4} {c.source:<16} {c.have}")
    todo = [t for c in found for t in c.todo]
    if not todo:
        print(f"complete. Build and check it: {COMMAND} --offline, then {COMMAND} gates")
        return 0
    print("\nNext:")
    for i, t in enumerate(todo, 1):
        print(f"  {i}. {t}")
    return 1
