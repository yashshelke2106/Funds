"""P4: compute every metric from the warehouse (D-054) with the definitions in src/metrics/core.py.

Outputs (data/metrics/, rebuilt each run):
  active_share_monthly.csv  fund x month: active share (main = equity + futures, D-020; equity_only = the brief's)
  turnover_monthly.csv      fund x month: turnover vs the previous month (ISIN changes mapped, D-026)
  returns_rolling.csv       fund x plan x month-end: trailing 12m / 24m return, excess, TE, IR
  fee_drag.csv              active fund: TER gap vs the comparator, Rs per Rs 1 lakh, aggregate at Q4 FY26 AUM
  fund_summary.csv          one row per active fund, the inputs P5 classifies on
Exclusions per D-055: options, ICICI 'covered call' rows and non-ordinary securities are dropped and both weight
sets renormalised (dropped share reported); no-ISIN rows stay as non-benchmark holdings.
"""
from __future__ import annotations

import math
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from src import config
from src.metrics import core

OUT = config.DATA / "metrics"
DB = config.DATA / "warehouse.duckdb"
COMPARATOR = "bandhan_n100"                      # D-055
INDEX_FUNDS = ("axis_n100", "bandhan_n100", "hdfc_n100")
WINDOWS = {"12m": 12, "24m": 24}
MIN_OBS = {"12m": 200, "24m": 400}               # a full window has ~245 / ~490 returns


# ---- holdings-based --------------------------------------------------------------------------
def _drop_keys(con) -> pd.DataFrame:
    """ICICI's written covered calls, which its files list among the shares without an ISIN (D-055). A fund may not sell
    shares it does not own, so a negative quantity gives them away even where the row does not say 'Covered call'
    (Infosys, Jul-2026: Rs 17 a share)."""
    return con.execute("""
        SELECT DISTINCT fund_id, strftime(month, '%Y-%m') AS month, 'NOISIN:' || name_key AS sec_key
        FROM staging.holdings
        WHERE section = 'equity' AND isin IS NULL
          AND (quantity < 0 OR lower(instrument_name) LIKE '%covered call%')""").df()


def iter_weights(con):
    """Yield (fund_id, month, w_main, w_equity_only, w_bench, dropped_main, dropped_equity_only, bench_dropped,
    n_dropped) per fund-month after the D-055 exclusions, each weight dict renormalised to 1 with zero entries
    removed. The single place the exclusions are applied; P4 and P5 both read weights through it."""
    w = con.execute("SELECT * FROM marts.fund_month_weights").df()
    cc = _drop_keys(con)
    calls = set(zip(cc.fund_id, cc.month, cc.sec_key))
    for (f, m), g in w.groupby(["fund_id", "month"]):
        drop = set(g.loc[g.non_ordinary, "sec_key"]) | {k for k in g.sec_key if (f, f"{m:%Y-%m}", k) in calls}
        bench, b_drop = core.renormalise(dict(zip(g.sec_key, g.w_bench)), drop)
        main, d_main = core.renormalise(dict(zip(g.sec_key, g.w_fund_main)), drop)
        eq, d_eq = core.renormalise(dict(zip(g.sec_key, g.w_fund_equity_only)), drop)
        nz = lambda d: {k: x for k, x in d.items() if x != 0}
        yield f, pd.Timestamp(m), nz(main), nz(eq), nz(bench), d_main, d_eq, b_drop, len(drop)


def active_share_monthly(con) -> pd.DataFrame:
    fm = con.execute("SELECT fund_id, month, available_from, role, report_group, option_net, no_isin_weight "
                     "FROM marts.fund_month").df()
    rows = []
    for f, m, wm, we, wb, d_main, d_eq, b_drop, n_drop in iter_weights(con):
        out = dict(fund_id=f, month=m.strftime("%Y-%m"), bench_dropped=b_drop, n_dropped_keys=n_drop)
        for v, wf, dropped in (("main", wm, d_main), ("equity_only", we, d_eq)):
            out[f"active_share_{v}"] = core.active_share(wf, wb)
            out[f"dropped_{v}"] = dropped
            out[f"n_holdings_{v}"] = len(wf)
            out[f"overlap_{v}"] = sum(min(wf.get(k, 0), wb.get(k, 0)) for k in set(wf) | set(wb))
        rows.append(out)
    a = pd.DataFrame(rows)
    fm["month"] = pd.to_datetime(fm.month).dt.strftime("%Y-%m")
    return a.merge(fm, on=["fund_id", "month"], how="left")


def turnover_monthly(con) -> pd.DataFrame:
    imap = dict(con.execute("SELECT old_isin, new_isin FROM staging.isin_changes").fetchall())
    by_fund: dict[str, list] = {}
    for f, m, wm, we, *_ in iter_weights(con):
        by_fund.setdefault(f, []).append((m, wm, we))
    rows = []
    for f, months in by_fund.items():
        months.sort(key=lambda t: t[0])
        for (m0, wm0, we0), (m1, wm1, we1) in zip(months, months[1:]):
            if (m1.to_period("M") - m0.to_period("M")).n == 1:
                rows.append(dict(fund_id=f, month=m1.strftime("%Y-%m"),
                                 turnover_main=core.turnover(wm0, wm1, imap),
                                 turnover_equity_only=core.turnover(we0, we1, imap)))
    return pd.DataFrame(rows, columns=["fund_id", "month", "turnover_main", "turnover_equity_only"])


# ---- return-based ----------------------------------------------------------------------------
def returns_rolling(con) -> pd.DataFrame:
    d = con.execute("SELECT fund_id, role, plan, date, fund_ret, bench_ret, excess_ret, n_tri_days "
                    "FROM marts.fund_daily").df()
    d["date"] = pd.to_datetime(d.date)
    first = d.groupby(["fund_id", "plan"]).date.min()
    ends = pd.period_range(config.WINDOW_START, config.WINDOW_END, freq="M").to_timestamp(how="end").normalize()
    rows = []
    for (f, p), g in d.groupby(["fund_id", "plan"]):
        g = g.sort_values("date")
        for end in ends:
            for wname, months in WINDOWS.items():
                start = end - pd.DateOffset(months=months)
                x = g[(g.date > start) & (g.date <= end)]
                r = dict(fund_id=f, role=g.role.iloc[0], plan=p, month_end=end.date(), window=wname, n_obs=len(x))
                # full window only: the plan's first return must fall within a week of the window start
                if first[(f, p)] > start + pd.Timedelta(days=7) or len(x) < MIN_OBS[wname]:
                    r["status"] = "insufficient_history"
                    rows.append(r)
                    continue
                years = months / 12
                rf, rb = core.period_return(x.fund_ret), core.period_return(x.bench_ret)
                af, ab = core.annualise(rf, years), core.annualise(rb, years)
                te = core.tracking_error(x.excess_ret)
                one = x[x.n_tri_days == 1]
                r.update(status="ok", fund_return=rf, bench_return=rb, fund_return_ann=af, bench_return_ann=ab,
                         excess_ann=af - ab, tracking_error=te, info_ratio=core.information_ratio(af - ab, te),
                         te_one_day_only=core.tracking_error(one.excess_ret), n_multi_day=int((x.n_tri_days > 1).sum()))
                rows.append(r)
    return pd.DataFrame(rows)


# ---- fees --------------------------------------------------------------------------------------
def plan_of(codes: pd.DataFrame) -> pd.Series:
    """'regular', 'direct' or '' for each scheme code. AMFI's scheme list has no plan for a few codes; the name its asset file
    gives the same code then says which plan it is. A code that neither names stays '' and is reported, not guessed."""
    listed, named = (codes[c].fillna("").str.strip().str.lower() for c in ("plan", "asset_name"))
    text = listed.where(listed.ne(""), named)
    return text.str.extract(r"\b(regular|direct)\b", expand=False).fillna("")


def regular_aaum_lakh(con) -> pd.DataFrame:
    """Jan-Mar 2026 AAUM of every regular-plan code (Growth + IDCW) of each study fund, found by the fund's exact
    AMFI scheme name in the pinned NAVAll (D-046). Codes with no AAUM row, and codes whose plan is unknown, are counted."""
    from src.ingest.amfi import navall_snapshot, parse_amfi_text
    a = parse_amfi_text(navall_snapshot().read_text(encoding="utf-8"), "navall")
    sm = con.execute("SELECT fund_id, regular_code FROM staging.scheme_map").df()
    names = a[["scheme_code", "scheme_name"]].merge(sm, left_on="scheme_code", right_on="regular_code")[["fund_id", "scheme_name"]]
    x = pd.read_excel(config.RAW / "aum" / "average-aum.xlsx", header=1)
    x = x[pd.to_numeric(x["AMFI Code"], errors="coerce").notna()].copy()
    x["scheme_code"], x["asset_name"] = x["AMFI Code"].astype(int), x["Scheme NAV Name"].astype(str)
    x["aaum_lakh"] = pd.to_numeric(x.iloc[:, 2], errors="coerce").fillna(0) + pd.to_numeric(x.iloc[:, 3], errors="coerce").fillna(0)
    m = a.merge(names, on="scheme_name").merge(x[["scheme_code", "asset_name", "aaum_lakh"]], on="scheme_code", how="left")
    plan = plan_of(m).mask(m.scheme_code.isin(sm.regular_code), "regular")
    unknown = m[plan == ""].groupby("fund_id").agg(codes_of_unknown_plan=("scheme_code", "nunique"),
                                                   aaum_lakh_of_unknown_plan=("aaum_lakh", "sum"))
    return m[plan == "regular"].groupby("fund_id").agg(
        regular_aaum_lakh=("aaum_lakh", "sum"), regular_codes=("scheme_code", "nunique"),
        regular_codes_without_aaum=("aaum_lakh", lambda s: int(s.isna().sum()))).join(unknown).fillna(
        {"codes_of_unknown_plan": 0, "aaum_lakh_of_unknown_plan": 0}).astype({"codes_of_unknown_plan": int}).reset_index()


def fee_drag(con) -> pd.DataFrame:
    t = con.execute(f"""SELECT fund_id, plan, ter_date, total, total_ex_costs FROM intermediate.ter_daily
                       WHERE ter_date BETWEEN DATE '{config.WINDOW_START}' AND DATE '{config.WINDOW_END}'""").df()
    roles = con.execute("SELECT fund_id, role, report_group, eligible FROM staging.universe").df()
    days_in_window = (config.WINDOW_END - config.WINDOW_START).days + 1
    idx = t[t.fund_id.isin(INDEX_FUNDS)]
    comps = {
        "bandhan": idx[idx.fund_id == COMPARATOR].set_index(["plan", "ter_date"])[["total", "total_ex_costs"]],
        "cheapest": idx.groupby(["plan", "ter_date"])[["total", "total_ex_costs"]].min(),
        "average": idx.groupby(["plan", "ter_date"])[["total", "total_ex_costs"]].mean(),
    }
    active = roles[(roles.role == "active") & roles.eligible]
    rows = []
    for f in active.fund_id:
        out = dict(fund_id=f)
        for plan in ("regular", "direct"):
            x = t[(t.fund_id == f) & (t.plan == plan)].set_index(["plan", "ter_date"])[["total", "total_ex_costs"]]
            for cname, c in comps.items():
                if plan == "direct" and cname != "bandhan":
                    continue
                j = x.join(c, rsuffix="_cmp", how="inner")
                tag = f"{plan}_vs_{cname}"
                gap = j.total - j.total_cmp
                out[f"days_{tag}"] = len(j)
                out[f"gap_pp_{tag}"] = float(gap.mean()) if len(j) else np.nan
                out[f"rs_per_lakh_{tag}"] = core.fee_drag_per_lakh(gap) if len(j) else np.nan
                if plan == "regular" and cname == "bandhan":
                    g2 = j.total_ex_costs - j.total_ex_costs_cmp
                    out["gap_pp_regular_vs_bandhan_ex_costs"] = float(g2.mean())
                    out["fund_ter_regular_mean"] = float(j.total.mean())
                    out["comparator_ter_regular_mean"] = float(j.total_cmp.mean())
        out["days_in_window"] = days_in_window
        rows.append(out)
    fd = pd.DataFrame(rows).merge(active[["fund_id", "report_group"]], on="fund_id")
    aum = regular_aaum_lakh(con)
    fd = fd.merge(aum, on="fund_id", how="left")
    # annual run-rate at Q4 FY26 regular AAUM: gap (pp) / 100 x AAUM; Rs lakh -> Rs crore (/100)
    fd["annual_cost_rs_crore_at_q4fy26_aaum"] = fd.gap_pp_regular_vs_bandhan / 100 * fd.regular_aaum_lakh / 100
    return fd


# ---- assembly ---------------------------------------------------------------------------------
def fund_summary(asm: pd.DataFrame, tov: pd.DataFrame, rr: pd.DataFrame, fd: pd.DataFrame, con) -> pd.DataFrame:
    u = con.execute("SELECT fund_id, role, amc, scheme_name, eligible, report_group FROM staging.universe").df()
    u = u[(u.role == "active") & u.eligible]
    a = asm.groupby("fund_id").agg(months_with_holdings=("month", "nunique"),
                                   active_share_main_mean=("active_share_main", "mean"),
                                   active_share_main_min=("active_share_main", "min"),
                                   active_share_main_max=("active_share_main", "max"),
                                   active_share_equity_only_mean=("active_share_equity_only", "mean")).reset_index()
    last = asm.sort_values("month").groupby("fund_id").tail(1)[["fund_id", "active_share_main"]].rename(
        columns={"active_share_main": "active_share_main_latest"})
    t = tov.groupby("fund_id").agg(turnover_main_mean=("turnover_main", "mean")).reset_index()
    end = config.WINDOW_END
    r = rr[(rr.status == "ok") & (rr.plan == "direct") & (pd.to_datetime(rr.month_end) == pd.Timestamp(end))]
    r24 = r[r.window == "24m"][["fund_id", "excess_ann", "tracking_error", "info_ratio", "fund_return_ann", "bench_return_ann"]].add_suffix("_24m").rename(columns={"fund_id_24m": "fund_id"})
    r12 = r[r.window == "12m"][["fund_id", "excess_ann", "tracking_error", "info_ratio"]].add_suffix("_12m").rename(columns={"fund_id_12m": "fund_id"})
    f = fd[["fund_id", "fund_ter_regular_mean", "comparator_ter_regular_mean", "gap_pp_regular_vs_bandhan",
            "rs_per_lakh_regular_vs_bandhan", "regular_aaum_lakh", "annual_cost_rs_crore_at_q4fy26_aaum"]]
    s = u.merge(a, on="fund_id", how="left").merge(last, on="fund_id", how="left").merge(t, on="fund_id", how="left")
    return s.merge(r24, on="fund_id", how="left").merge(r12, on="fund_id", how="left").merge(f, on="fund_id", how="left")


def run(db: Path = DB, out: Path = OUT) -> dict[str, pd.DataFrame]:
    con = duckdb.connect(str(db), read_only=True)
    try:
        asm = active_share_monthly(con)
        tov = turnover_monthly(con)
        rr = returns_rolling(con)
        fd = fee_drag(con)
        fs = fund_summary(asm, tov, rr, fd, con)
    finally:
        con.close()
    out.mkdir(parents=True, exist_ok=True)
    res = dict(active_share_monthly=asm, turnover_monthly=tov, returns_rolling=rr, fee_drag=fd, fund_summary=fs)
    for k, v in res.items():
        v.to_csv(out / f"{k}.csv", index=False)
    print(f"metrics -> {out}: " + ", ".join(f"{k} {len(v)}" for k, v in res.items()))
    return res
