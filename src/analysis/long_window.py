"""Five years against an index fund the investor could have bought: one test per active fund and plan.

Two years are too short to tell skill from noise (inference.py). The TRI on disk starts in Sep-2023 (D-013), so a longer
window needs another yardstick: Axis Nifty 100 Index Fund, same plan. It is the only Nifty 100 index fund on disk with a
NAV before Feb-2022, and it shows what the investor could have held instead, after that fund's own expenses.

  calendar    dates on which both funds have a NAV. From the TRI's first day on, only its trading days count (D-014).
              Before it no calendar is on disk, so weekend NAVs are dropped instead. Nothing is filled forward: a missing
              NAV makes the next return span the gap in both funds.
  window      60 months to config.WINDOW_END, with V1's full-window rule (D-056): the first return falls within a week of
              the start and there are at least 200 returns a year. The last NAV must also fall within a week of the end.
              A shorter history gets status insufficient_history and no result.
  excess_ann  difference of the two annualised compounded returns, as in V1. t_nw tests the mean daily difference
              (inference.py), so the two can differ in sign when both are close to zero.
  q_bh        Benjamini-Hochberg within one plan, over the funds with the full five years.

Read the result with care. Only schemes in today's AMFI file are here, so a fund that closed or was merged away before
then is missing, which flatters the group. AMFI's files and mfapi print today's names and categories even for old dates,
and the TER files show the names in use only for the study window. So a merger into a scheme, or a change of category or of
fundamental attributes, before that cannot be seen on disk. scheme_checks looks for a broken or jumping NAV series, the one
trace such an event could leave there; a merger normally leaves none.

Outputs (data/analysis/):
  long_window.csv             one row per active fund and plan: status ok, or insufficient_history with the reason
  long_window_comparator.csv  the index fund against the TRI over 24 months, to convert between the two yardsticks
  long_window_checks.csv      what the files on disk can show about the continuity of each scheme code
"""
from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd

from src import config
from src.analysis.inference import ALPHA, PLANS, START_SLACK, Z_ALPHA, add_q_values, newey_west_t
from src.ingest.nav import parse_mfapi
from src.ingest.ter import norm_name
from src.metrics import core
from src.quality.nav_checks import check_nav

OUT = config.DATA / "analysis"
DB = config.DATA / "warehouse.duckdb"
COMPARATOR = "axis_n100"
MONTHS, MIN_OBS = 60, 1000                      # V1 asks for 200 returns a year (compute.MIN_OBS)
BRIDGE_MONTHS, BRIDGE_MIN_OBS = 24, 400         # the study window, where the index fund and the TRI overlap
COLS = ["fund_id", "plan", "comparator_fund_id", "comparator_label", "start", "end", "years", "n_obs", "fund_return_ann",
        "comparator_return_ann", "excess_ann", "tracking_error", "t_nw", "p_nw", "q_bh", "significant_5pct_bh", "status",
        "reason"]
BRIDGE_COLS = ["comparator_fund_id", "comparator_label", "plan", "start", "end", "years", "n_obs", "comparator_return_ann",
               "tri_return_ann", "comparator_excess_ann", "tracking_error"]


class LongWindowError(RuntimeError):
    pass


# ---- one pair of funds ------------------------------------------------------------------------
def common_returns(fund: pd.Series, comparator: pd.Series, tri_days: pd.DatetimeIndex) -> pd.DataFrame:
    """Returns of both funds between consecutive trading days on which both have a NAV, indexed by the later day;
    prev_date is the earlier one."""
    nav = pd.concat([fund.rename("fund"), comparator.rename("comparator")], axis=1, join="inner").sort_index()
    traded = nav.index.isin(tri_days) | ((nav.index < tri_days.min()) & (nav.index.dayofweek < 5))
    nav = nav[traded]
    r = nav / nav.shift() - 1
    r["prev_date"] = nav.index.to_series().shift()
    return r.iloc[1:]


def compare(r: pd.DataFrame, end, months: int = MONTHS, min_obs: int = MIN_OBS) -> dict:
    """Fund against comparator over the `months` to `end`, or the reason there is no result. start and end are the first
    and last NAV dates used; for a short history, `years` is the span on file, never the full window."""
    end = pd.Timestamp(end)
    start = end - pd.DateOffset(months=months)
    x = r[(r.index > start) & (r.index <= end)]
    out = dict(status="insufficient_history", n_obs=len(x))
    if x.empty:
        return out | dict(reason=f"no NAV on file between {start:%Y-%m-%d} and {end:%Y-%m-%d}")
    first, last = x.prev_date.iloc[0], x.index[-1]
    out |= dict(start=first.date(), end=last.date(), years=(last - first).days / 365.25)
    if r.index[0] > start + START_SLACK:
        return out | dict(reason=f"NAV history on file starts on {r.prev_date.iloc[0]:%Y-%m-%d}; a {months}-month window to "
                                 f"{end:%Y-%m-%d} needs it by {start:%Y-%m-%d}")
    if last < end - START_SLACK:
        return out | dict(reason=f"NAV history on file ends on {last:%Y-%m-%d}, before the window ends on {end:%Y-%m-%d}")
    if len(x) < min_obs:
        return out | dict(reason=f"only {len(x)} daily returns; a full {months}-month window has at least {min_obs}")
    years = months / 12
    fund, comparator = (core.annualise(core.period_return(x[c]), years) for c in ("fund", "comparator"))
    t, p = newey_west_t(x.fund - x.comparator)
    return out | dict(status="ok", years=years, fund_return_ann=fund, comparator_return_ann=comparator,
                      excess_ann=fund - comparator, tracking_error=core.tracking_error(x.fund - x.comparator), t_nw=t, p_nw=p)


# ---- all funds --------------------------------------------------------------------------------
def nav_series(code: int, raw_nav: Path) -> pd.Series:
    path = Path(raw_nav) / f"{code}.json"
    if not path.exists():
        raise LongWindowError(f"{path} is missing. Run the nav step first: python run_pipeline.py nav")
    _, d = parse_mfapi(json.loads(path.read_text(encoding="utf-8")), code)
    return pd.Series(d.nav.to_numpy(), index=pd.DatetimeIndex(d.nav_date), name=code)


def load(scheme_map: pd.DataFrame, raw_nav: Path, plans=PLANS) -> dict[tuple[str, str], pd.Series]:
    """Full NAV history of every active fund and of the comparator, keyed by (fund_id, plan)."""
    s = scheme_map[(scheme_map.role == "active") | (scheme_map.fund_id == COMPARATOR)].set_index("fund_id")
    if COMPARATOR not in s.index:
        raise LongWindowError(f"{COMPARATOR} is not in scheme_map.csv, so there is nothing to compare with")
    return {(f, plan): nav_series(int(s.at[f, f"{plan}_code"]), raw_nav) for f in sorted(s.index) for plan in plans}


def long_window(navs: dict[tuple[str, str], pd.Series], label: str, tri_days: pd.DatetimeIndex,
                end=config.WINDOW_END) -> pd.DataFrame:
    """One row per active fund and plan, sorted by those keys."""
    start = pd.Timestamp(end) - pd.DateOffset(months=MONTHS)
    rows = []
    for (f, plan), nav in navs.items():
        if f == COMPARATOR and nav.index.min() > start:
            raise LongWindowError(f"{label}, {plan} plan: NAV starts on {nav.index.min():%Y-%m-%d}, after the window starts on "
                                  f"{start:%Y-%m-%d}. Choose a comparator with a longer history")
        if f != COMPARATOR:
            r = common_returns(nav, navs[(COMPARATOR, plan)], tri_days)
            rows.append(dict(fund_id=f, plan=plan, comparator_fund_id=COMPARATOR, comparator_label=label, **compare(r, end)))
    out = add_q_values(pd.DataFrame(rows).reindex(columns=COLS), ["plan"])
    return out.sort_values(["fund_id", "plan"]).reset_index(drop=True)[COLS]


def scheme_checks(navs: dict[tuple[str, str], pd.Series], ter_names: pd.DataFrame, tri_days: pd.DatetimeIndex,
                  end=config.WINDOW_END) -> pd.DataFrame:
    """The project's NAV rules (nav_checks.py) on the five years, which the quality step does not reach, plus the largest
    one-day gap to the index fund and the names in the TER files. A non-positive or duplicate NAV stops the step."""
    end = pd.Timestamp(end)
    start = end - pd.DateOffset(months=MONTHS)
    rows = []
    for (f, plan), nav in navs.items():
        w = nav[(nav.index >= start) & (nav.index <= end)]
        issues = check_nav(pd.DataFrame({"scheme_code": nav.name, "nav_date": w.index, "nav": w.to_numpy()}))
        if (issues.severity == "fail").any():
            bad = issues[issues.severity == "fail"].iloc[0]
            raise LongWindowError(f"{f}, {plan} plan: {bad.detail} on {bad.nav_date}. Check data/raw/nav/{nav.name}.json")
        if f == COMPARATOR:
            continue
        x = common_returns(w, navs[(COMPARATOR, plan)], tri_days)
        gap, move = (x.fund - x.comparator).abs(), x.fund.abs()
        names = ter_names[ter_names.fund_id == f].sort_values(["min", "max", "scheme_name"]).scheme_name.tolist()
        caution = [f"{i.check} on {i.nav_date} ({i.detail})" for i in issues.itertuples()]
        if start - pd.DateOffset(months=12) < nav.index.min() <= start:      # D-012: launch money may still be going in
            caution.append(f"first NAV on {nav.index.min():%Y-%m-%d}, under 12 months before the window starts")
        rows.append(dict(fund_id=f, plan=plan, first_nav=nav.index.min().date(),
                         largest_move=x.fund[move.idxmax()], largest_move_date=move.idxmax().date(),
                         largest_gap_to_index_fund=(x.fund - x.comparator)[gap.idxmax()], largest_gap_date=gap.idxmax().date(),
                         renamed_in_ter_files=len({norm_name(n) for n in names}) > 1, names_in_ter_files=" | ".join(names),
                         caution="; ".join(caution) or None))
    return pd.DataFrame(rows).sort_values(["fund_id", "plan"]).reset_index(drop=True)


def comparator_vs_tri(con, label: str, end=config.WINDOW_END) -> pd.DataFrame:
    """How far the index fund itself was from the TRI. Over one window the two yardsticks add up exactly:
    excess over the TRI = excess over the index fund + comparator_excess_ann."""
    rows = []
    for plan in PLANS:
        r = con.execute("SELECT date, prev_date, fund_ret AS fund, bench_ret AS comparator FROM marts.fund_daily "
                        "WHERE fund_id = ? AND plan = ? ORDER BY date", [COMPARATOR, plan]).df()
        r = r.assign(date=pd.to_datetime(r.date), prev_date=pd.to_datetime(r.prev_date)).set_index("date")
        c = compare(r, end, BRIDGE_MONTHS, BRIDGE_MIN_OBS)
        if c["status"] != "ok":
            raise LongWindowError(f"{COMPARATOR} {plan} against the TRI: {c['reason']}")
        rows.append(dict(comparator_fund_id=COMPARATOR, comparator_label=label, plan=plan, start=c["start"], end=c["end"],
                         years=c["years"], n_obs=c["n_obs"], comparator_return_ann=c["fund_return_ann"],
                         tri_return_ann=c["comparator_return_ann"], comparator_excess_ann=c["excess_ann"],
                         tracking_error=c["tracking_error"]))
    return pd.DataFrame(rows)[BRIDGE_COLS]


# ---- report -----------------------------------------------------------------------------------
def summary(t: pd.DataFrame, bridge: pd.DataFrame, checks: pd.DataFrame, events: pd.DataFrame) -> str:
    lines = [f"{'plan':<8}{'five years':>11}{'beat it':>9}{'p < 0.05':>10}{'q <= 0.05':>11}{'lowest q':>10}"
             f"{'excess needed for p < 0.05':>28}"]
    ok, short = t[t.status == "ok"], t[t.status != "ok"]
    for plan, g in ok.groupby("plan"):
        # t = mean / se and tracking error = sd x sqrt(252), so the plain standard error is close enough for a scale
        needed = (g.tracking_error / g.years ** 0.5).median() * Z_ALPHA * 100
        lines.append(f"{plan:<8}{len(g):>11}{(g.excess_ann > 0).sum():>9}{(g.p_nw < ALPHA).sum():>10}"
                     f"{g.significant_5pct_bh.sum():>11}{g.q_bh.min():>10.3f}{f'{needed:.1f} pp a year (median)':>28}")
    for x in ok[ok.p_nw < ALPHA].sort_values(["plan", "p_nw"]).itertuples():
        after = "still significant" if x.significant_5pct_bh else "not significant"
        lines.append(f"  p < 0.05 before the correction: {x.fund_id}, {x.plan}: {x.excess_ann * 100:+.2f}% a year, "
                     f"t {x.t_nw:+.2f}, p {x.p_nw:.4f}, q {x.q_bh:.3f}, {after} after it")
    lines.append(f"  no full five years: {', '.join(short.fund_id.unique()) or 'none'}")
    for x in bridge.itertuples():
        lines.append(f"  {x.comparator_label}, {x.plan} plan, against the TRI over {x.years:.0f} years: "
                     f"{x.comparator_excess_ann * 100:+.2f}% a year, tracking error {x.tracking_error * 100:.2f}%")
    c = checks.merge(ok[["fund_id", "plan"]])
    big = c.loc[c.largest_gap_to_index_fund.abs().idxmax()]
    gone = (events.event == "closed_merged_or_recategorised").sum()
    lines.append(f"  scheme checks: {c.fund_id[c.renamed_in_ter_files].nunique()} of {c.fund_id.nunique()} funds renamed in the "
                 f"TER files; largest one-day gap to the index fund {big.largest_gap_to_index_fund * 100:+.1f}% ({big.fund_id}, "
                 f"{big.largest_gap_date}); large-cap scheme codes gone since {config.SURVIVORSHIP_SNAPSHOT_DATE}: {gone}")
    for x in c[c.caution.notna()].itertuples():
        lines.append(f"  caution: {x.fund_id}, {x.plan}: {x.caution}")
    lines.append(f"  not visible: funds closed or merged away before {config.SURVIVORSHIP_SNAPSHOT_DATE}, and earlier mergers "
                 f"into these schemes or changes of category")
    return "\n".join(lines)


def run(db: Path = DB, raw_nav: Path = config.RAW_NAV, reference: Path = config.REFERENCE, quality: Path = config.QUALITY,
        out: Path = OUT) -> dict[str, pd.DataFrame]:
    needed = [reference / "scheme_map.csv", reference / "scheme_events.csv", quality / "ter_api_scheme_names.csv", Path(db)]
    missing = [str(p) for p in needed if not p.exists()]
    if missing:
        raise LongWindowError("inputs missing (run the universe, ter and warehouse steps first): " + ", ".join(missing))
    scheme_map = pd.read_csv(reference / "scheme_map.csv")
    events = pd.read_csv(reference / "scheme_events.csv")
    ter_names = pd.read_csv(quality / "ter_api_scheme_names.csv")
    navs = load(scheme_map, raw_nav)
    label = scheme_map.set_index("fund_id").at[COMPARATOR, "scheme_name"]
    con = duckdb.connect(str(db), read_only=True)
    try:
        tri_days = pd.DatetimeIndex(con.execute("SELECT tri_date FROM intermediate.tri_calendar ORDER BY tri_date").df().tri_date)
        bridge = comparator_vs_tri(con, label)
    finally:
        con.close()
    checks = scheme_checks(navs, ter_names, tri_days)            # first: a bad NAV must stop the step before any result
    t = long_window(navs, label, tri_days)
    out.mkdir(parents=True, exist_ok=True)
    res = dict(long_window=t, long_window_comparator=bridge, long_window_checks=checks)
    for k, v in res.items():
        v.to_csv(out / f"{k}.csv", index=False)
    print(f"long window -> {out / 'long_window.csv'}: {t.fund_id.nunique()} active funds vs {label}, same plan, "
          f"{MONTHS} months to {config.WINDOW_END}")
    print(summary(t, bridge, checks, events))
    return res
