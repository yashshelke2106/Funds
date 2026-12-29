"""Coverage step: active share for every diversified equity fund in the workbooks on disk. Writes data/coverage/.

  python -c "from src.coverage.run import run; run()"

Outputs: fund_month.csv, fund.csv, benchmark.csv, proxy_check.csv, positions.parquet. Weights and shares are fractions.
These funds have holdings only. Fees and returns are on disk for V1's large-cap funds alone, so nothing here says what an
extra fund costs or earned. The step stops if V1's published active share (data/metrics) is not reproduced to 1e-9.
"""
from __future__ import annotations

import math
from pathlib import Path

import pandas as pd

from src import config
from src.coverage import benchmarks, ingest, universe
from src.coverage.benchmarks import LABEL, Weights
from src.coverage.compute import fund_months
from src.coverage.universe import CATEGORY_ORDER, CoverageError

OUT = config.DATA / "coverage"
V1_MONTHLY = config.DATA / "metrics" / "active_share_monthly.csv"
MIN_MONTHS = 9
V1_TOL = 1e-9
FUND_MONTH_COLS = ["fund_key", "amc_slug", "scheme_name", "category", "benchmark_id", "month", "status", "reason",
                   "active_share_main", "active_share_equity_only", "out_of_index_weight", "n_holdings", "equity_weight_raw",
                   "unallocated_derivative_weight", "recon_gap_lakh", "nav_lakh", "source_file", "source_sheet"]
METRICS = FUND_MONTH_COLS[8:16]
FUND_COLS = ["fund_key", "v1_fund_id", "amc", "amc_slug", "scheme_name", "label", "category", "benchmark_id", "months_ok",
             "months_found", "first_month", "latest_month", "active_share_mean", "active_share_min", "active_share_max",
             "active_share_latest", "active_share_equity_only_mean", "out_of_index_weight_latest", "n_holdings_latest",
             "equity_weight_latest", "nav_lakh_latest", "publishable", "not_publishable_reason"]
POSITION_COLS = ["fund_key", "month", "isin", "sec_key", "name", "industry", "w_fund_main", "w_bench", "active_weight"]


def why_not_publishable(months_ok: int, latest: str | None, release: pd.Period) -> str:
    """'' when a fund may be shown: at least 9 reconciled months, the latest within one month of the release month."""
    if months_ok == 0:
        return "no month reconciled"
    why = []
    if months_ok < MIN_MONTHS:
        why.append(f"only {months_ok} reconciled month{'s' if months_ok > 1 else ''}, {MIN_MONTHS} needed")
    if (release - pd.Period(latest, "M")).n > 1:
        why.append(f"latest reconciled month is {latest}, more than one month before the release month {release}")
    return "; ".join(why)


def fund_table(fm: pd.DataFrame, uni: pd.DataFrame, release: pd.Period) -> pd.DataFrame:
    """One row per fund with at least one fund-month found, in category then name order."""
    rows = []
    for u in uni[uni["fund_key"].isin(fm["fund_key"])].itertuples():
        g = fm[fm["fund_key"] == u.fund_key]
        ok = g[g["status"] == "ok"].sort_values("month")
        last = ok.iloc[-1] if len(ok) else None
        why = why_not_publishable(len(ok), last["month"] if len(ok) else None, release)
        row = dict(fund_key=u.fund_key, v1_fund_id=u.v1_fund_id, amc=u.amc, amc_slug=u.amc_slug, scheme_name=u.scheme_name,
                   label=u.label, category=u.category, benchmark_id=u.benchmark_id, months_ok=len(ok), months_found=len(g),
                   publishable=not why, not_publishable_reason=why)
        if len(ok):
            a = ok["active_share_main"]
            row.update(first_month=ok["month"].iloc[0], latest_month=last["month"], active_share_mean=a.mean(),
                       active_share_min=a.min(), active_share_max=a.max(), active_share_latest=last["active_share_main"],
                       active_share_equity_only_mean=ok["active_share_equity_only"].mean(),
                       out_of_index_weight_latest=last["out_of_index_weight"], n_holdings_latest=last["n_holdings"],
                       equity_weight_latest=last["equity_weight_raw"], nav_lakh_latest=last["nav_lakh"])
        rows.append(row)
    f = pd.DataFrame(rows, columns=FUND_COLS)
    order = f["category"].map({c: i for i, c in enumerate(CATEGORY_ORDER)})
    f["n_holdings_latest"] = f["n_holdings_latest"].astype("Int64")
    return f.assign(_o=order).sort_values(["_o", "fund_key"]).drop(columns="_o").reset_index(drop=True)


def display_names(rows: pd.DataFrame, name_source: str) -> dict[str, tuple]:
    """{sec_key: (isin, name, industry)}: one spelling per security, whichever fund holds it. From its latest month: the
    Nifty 500 portfolio's spelling, else the one most sheets print. A line with an industry beats a line without."""
    eq = rows[rows["section"] == "equity"]
    eq = eq[eq["month"] == eq.groupby("sec_key")["month"].transform("max")]
    eq = eq.assign(no_industry=eq["industry"].fillna("-").str.strip().eq("-"), other=eq["fund_key"].ne(name_source),
                   rarity=-eq.groupby(["sec_key", "instrument_name"])["month"].transform("size"))
    eq = eq.sort_values(["sec_key", "no_industry", "other", "rarity", "instrument_name"]).drop_duplicates("sec_key")
    eq["industry"] = eq["industry"].where(~eq["no_industry"], None)
    return {k: tuple(v) for k, *v in eq[["sec_key", "isin", "instrument_name", "industry"]].itertuples(index=False)}


def positions(funds: pd.DataFrame, kept: dict[tuple[str, str], tuple[Weights, Weights]], rows: pd.DataFrame,
              name_source: str) -> pd.DataFrame:
    """Latest reconciled month of each publishable fund: every security in the fund or its benchmark."""
    info, out = display_names(rows, name_source), []
    for f in funds[funds["publishable"]].itertuples():
        main, bench = kept[f.fund_key, f.latest_month]
        for k in sorted(set(main) | set(bench)):
            isin, name, industry = info[k]
            w, b = main.get(k, 0.0), bench.get(k, 0.0)
            out.append((f.fund_key, f.latest_month, isin, k, name, industry, w, b, w - b))
    return pd.DataFrame(out, columns=POSITION_COLS)


def check_against_v1(fm: pd.DataFrame, path: Path = V1_MONTHLY) -> str:
    """V1's 17 funds must get V1's numbers. Skipped, and said so, only when V1's metrics have not been built."""
    if not path.exists():
        return f"V1 match: not checked, {path.name} is missing (run the metrics step first)"
    v = pd.read_csv(path)
    x = v.merge(fm[fm["v1_fund_id"] != ""], left_on=["fund_id", "month"], right_on=["v1_fund_id", "month"], how="left",
                suffixes=("_v1", ""))
    gap = max((x[f"{c}_v1"] - x[c]).abs().max(skipna=False) for c in ("active_share_main", "active_share_equity_only"))
    if not gap <= V1_TOL:
        off = x[~((x["active_share_main_v1"] - x["active_share_main"]).abs() <= V1_TOL)]
        raise CoverageError(f"V1 active share not reproduced (largest gap {gap}): "
                            f"{off[['fund_id', 'month']].values.tolist()[:10]}")
    return f"V1 match: {len(x)}/{len(v)} fund-months of {v['fund_id'].nunique()} funds, largest difference {gap:.1e}"


def summary(funds: pd.DataFrame, fm: pd.DataFrame) -> pd.DataFrame:
    """By category: funds, publishable funds, min/median/max of the publishable funds' mean active share, exclusions."""
    p = funds[funds["publishable"]].groupby("category")["active_share_mean"].agg(["size", "min", "median", "max"])
    out = funds.groupby("category").size().rename("funds").to_frame().join(p.rename(columns={"size": "publishable"}))
    out["excluded_fund_months"] = fm[fm["status"] == "excluded"].groupby("category").size()
    out = out.reindex([c for c in CATEGORY_ORDER if c in out.index])
    return out.fillna({"publishable": 0, "excluded_fund_months": 0}).astype({"publishable": int, "excluded_fund_months": int})


def run(out: Path = OUT) -> dict[str, pd.DataFrame]:
    uni, navall = universe.run()
    schemes = benchmarks.index_schemes(navall)
    universe.check_title_keys(schemes, navall)
    data = ingest.run(pd.concat([uni, schemes], ignore_index=True), universe.load_aliases())
    bench, bench_table, pairs = benchmarks.build(data, schemes)
    futures_ref = schemes[schemes["index_id"].str.startswith("ref_")].set_index("fund_key")["index_id"]
    with_isin = data.rows[data.rows["fund_key"].isin(futures_ref.index) & data.rows["isin"].notna()]
    index_weights = {(futures_ref[f], m): w for (f, m), w in benchmarks.portfolio_weights(with_isin).items()}

    active = uni[uni["in_universe"]]
    meta = data.meta.merge(active[["fund_key", "v1_fund_id", "scheme_name", "category", "benchmark_id"]], on="fund_key")
    fm, kept = fund_months(data.rows, meta, bench, index_weights)
    fm.loc[fm["status"] != "ok", METRICS] = math.nan          # an excluded row keeps its reason and no number
    fm["n_holdings"] = fm["n_holdings"].astype("Int64")
    fm = fm.sort_values(["fund_key", "month"]).reset_index(drop=True)
    funds = fund_table(fm, active, pd.Period(config.WINDOW_END, "M"))
    name_source = universe.fund_key(bench_table.set_index("benchmark_id").at["nifty500", "built_from"])
    pos = positions(funds, kept, data.rows, name_source)
    v1_line = check_against_v1(fm)

    out.mkdir(parents=True, exist_ok=True)
    res = dict(fund_month=fm[FUND_MONTH_COLS], fund=funds, benchmark=bench_table, proxy_check=pairs, positions=pos)
    for name, df in res.items():
        if name == "positions":
            df.to_parquet(out / f"{name}.parquet", index=False)
        else:
            df.to_csv(out / f"{name}.csv", index=False)

    n_ok, n_out = int((fm["status"] == "ok").sum()), int((fm["status"] != "ok").sum())
    outside = [s for s in data.outside_window if s.split(": ")[1].split(" ")[0] in set(active["fund_key"])]
    active_keys = set(active["fund_key"])
    listed = sum(c.split(": ")[1] in active_keys for c in data.contents)
    print(f"coverage -> {out}: {len(funds)} of {len(active)} live schemes in AMFI's 11 diversified-equity categories have a "
          f"portfolio on disk; {int(funds['publishable'].sum())} publishable")
    print(f"matched titles: {n_ok + n_out + listed + len(outside)} = {n_ok} fund-months ok + {n_out} excluded + {listed} "
          f"contents-sheet matches + {len(outside)} outside the study window")
    print(v1_line)
    print(f"index-fund stand-ins: {len(pairs)} same-index pairs, active share between them at most "
          f"{pairs['active_share_between'].max():.4f} (median {pairs['active_share_between'].median():.4f})")
    with pd.option_context("display.width", 160, "display.float_format", "{:.3f}".format):
        print(summary(funds, fm).to_string())
    for r in fm[fm["status"] != "ok"].itertuples():
        print(f"  excluded: {r.fund_key} {r.month}: {r.reason}")
    for f in funds[~funds["publishable"]].itertuples():
        print(f"  not publishable: {f.label}: {f.not_publishable_reason}")
    return res


assert set(universe.BENCHMARK_OF.values()) == set(LABEL), "every category's benchmark needs a label and weights"
