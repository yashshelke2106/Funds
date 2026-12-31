"""Publish step: turn the pipeline's outputs into the static JSON files the website reads (site/data/v1, spec 5.5).

  meta.json          release, windows, counts, categories, benchmarks, sources, checks, headline figures, limitations
  funds.json         one summary per fund
  funds/<slug>.json  one detail per fund: monthly active share, holdings, fees, returns, provenance
  manifest.json      sha256 of every file above plus the combined hash of the raw inputs

Rules (src/publish/verify.py checks the finished files again, with no access to raw data):
  - Fractions stay fractions (0.34, not 34) and are rounded to 6 decimals; row order is fixed. The only timestamp is
    meta.built_at, and it is kept when nothing else changed, so an unchanged release gives an empty diff.
  - Index weights appear only for stocks a fund holds and its ten largest index stocks not held. Index levels, index
    returns and daily series are never published: they are licensed data.
  - The label index_like / more_active exists only for large-cap funds with portfolios, because the 0.40 cut-off comes
    from those funds (D-057). It is a neutral name for "12-month mean active share below 0.40".
  - Strict mode (the default) refuses to build unless the release checks ran and passed and the inference outputs exist.
    `--allow-unchecked` builds anyway and marks the bundle "checks not run"; verify refuses such a bundle.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from src import config
from src.analysis.run import THRESHOLD_MAIN
from src.codehash import code_sha256
from src.export.powerbi import fund_label
from src.publish import names, verify
from src.report import numbers

SCHEMA_VERSION = "1.0.0"
OUT = config.ROOT / "site" / "data" / "v1"
COMPARATOR = "bandhan_n100"          # the index fund every fee is compared with (D-055)
LABEL_CATEGORY = "Large Cap"
INDEX_LIKE, MORE_ACTIVE = "index_like", "more_active"
TOP = 10                             # rows in each "what drives the difference" list
DUE_DAY = 12                         # month M is due on this site from the 12th of M+1
AAUM_QUARTER = ("2026-01", "2026-03")   # the quarter named in fee_drag.csv's column annual_cost_rs_crore_at_q4fy26_aaum
V1_TOLERANCE = 0.001                 # the coverage and V1 measurements of one fund-month may differ by this much
TRI_LABEL = "Nifty 100 with dividends"
NAME = "Closet Index Monitor"
CATEGORY_ORDER = ["Large Cap", "Large & Mid Cap", "Mid Cap", "Small Cap", "Flexi Cap", "Multi Cap", "Focused", "Value",
                  "Contra", "Dividend Yield", "ELSS"]
EXCLUSION_TEXT = {"nav_history_shorter_than_window": "NAV history is shorter than the 24-month window"}


class PublishError(RuntimeError):
    """The bundle cannot be built from these inputs; the message says what to run or fix."""


# ---- small helpers ---------------------------------------------------------------------------
def r6(x) -> float | None:
    """Rounded float for JSON; NaN and None become null, minus zero becomes zero."""
    if x is None or pd.isna(x):
        return None
    return round(float(x), 6) + 0.0


def text(x) -> str | None:
    return None if x is None or pd.isna(x) or str(x).strip() == "" else str(x)


def month_range(first: str, last: str) -> list[str]:
    return [str(p) for p in pd.period_range(first, last, freq="M")]


def due_date(month: str) -> date:
    """The day from which this site should hold `month`: the 12th of the next month."""
    p = pd.Period(month, freq="M") + 1
    return date(p.year, p.month, DUE_DAY)


def dumps(obj) -> str:
    """JSON with one line per row: a dict or list that holds only plain values stays on one line, so a diff shows which
    fund-month or holding changed."""
    def plain(v) -> bool:
        return not isinstance(v, (dict, list)) or not v

    def fmt(v, pad: str) -> str:
        items = v.values() if isinstance(v, dict) else v if isinstance(v, list) else ()
        if plain(v) or all(plain(i) for i in items):
            return json.dumps(v, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        inner = pad + " "
        if isinstance(v, dict):
            body = [f"{inner}{json.dumps(k, ensure_ascii=False)}:{fmt(i, inner)}" for k, i in v.items()]
            return "{\n" + ",\n".join(body) + f"\n{pad}}}"
        return "[\n" + ",\n".join(inner + fmt(i, inner) for i in v) + f"\n{pad}]"
    return fmt(obj, "") + "\n"


# ---- reading the pipeline's outputs ------------------------------------------------------------
def _need(path: Path, step: str) -> Path:
    if not path.exists():
        raise PublishError(f"{path} is missing; run `python run_pipeline.py {step}` first")
    return path


def _ter_means(db: Path) -> pd.DataFrame:
    """Mean TER of each fund and of the comparator over the days both have, per plan: the join src/metrics/compute.py
    uses for the gap. fee_drag.csv holds TER levels only for the regular plan."""
    import duckdb
    con = duckdb.connect(str(_need(db, "warehouse")), read_only=True)
    try:
        return con.execute(f"""
            SELECT f.fund_id, f.plan, avg(f.total) AS ter, avg(c.total) AS comparator_ter, count(*) AS n_days
            FROM intermediate.ter_daily f JOIN intermediate.ter_daily c
              ON c.fund_id = '{COMPARATOR}' AND c.plan = f.plan AND c.ter_date = f.ter_date
            WHERE f.ter_date BETWEEN DATE '{config.WINDOW_START}' AND DATE '{config.WINDOW_END}'
            GROUP BY 1, 2""").df()
    finally:
        con.close()


def _last_dates(data: Path) -> dict[str, str]:
    """Last date held for each downloaded source. Dates only: the values stay out of the bundle."""
    tri = pd.read_parquet(_need(data / "interim" / "benchmark_tri.parquet", "benchmark"), columns=["date"])
    ter = pd.read_parquet(_need(data / "interim" / "ter_daily.parquet", "ter"), columns=["ter_date"])
    nav = pd.read_parquet(_need(data / "interim" / "nav.parquet", "nav"), columns=["nav_date"])
    return {"tri": str(tri.date.max()), "ter": str(ter.ter_date.max()), "nav": str(nav.nav_date.max()),
            "amfi": config.NAVALL_SNAPSHOT_DATE.isoformat()}


def _former_names(data: Path, universe: pd.DataFrame) -> dict[str, list[str]]:
    """{fund_id: names the fund had earlier in the window}. Only large-cap funds have expense-ratio files."""
    ter = pd.read_parquet(_need(data / "interim" / "ter_daily.parquet", "ter"), columns=["fund_id", "scheme_name", "ter_date"])
    last = ter.groupby(["fund_id", "scheme_name"]).ter_date.max().reset_index()
    now = dict(zip(universe.fund_id, universe.scheme_name))
    return {f: names.former_names(zip(g.scheme_name, g.ter_date), now[f]) for f, g in last.groupby("fund_id") if f in now}


def _ops(data: Path, strict: bool) -> dict:
    """gates.json and inputs_manifest.json from the ops step. Strict mode needs both, for this release, and a pass."""
    release, out = config.WINDOW_END.strftime("%Y-%m"), {}
    for key, name in (("gates", "gates.json"), ("inputs", "inputs_manifest.json")):
        p = data / "ops" / name
        if not p.exists():
            if strict:
                raise PublishError(f"{p} is missing. Run `python run_pipeline.py gates` first, or build a preview with "
                                   "`python -m src.publish.build --allow-unchecked`")
            out[key] = None
            continue
        out[key] = json.loads(p.read_text(encoding="utf-8"))
        if out[key].get("release") != release:
            raise PublishError(f"{p} is for release {out[key].get('release')}, but the build is for {release}. "
                               "Rerun the gates step")
    if out["gates"] and out["gates"].get("status") != "pass":
        failed = [f"{g['id']} {g['label']}" for g in out["gates"].get("gates", []) if g.get("status") == "fail"]
        raise PublishError(f"release checks did not pass: {', '.join(failed) or 'status ' + str(out['gates'].get('status'))}")
    return out


def load_inputs(data: Path = config.DATA, strict: bool = True) -> dict:
    cov, met, ana = data / "coverage", data / "metrics", data / "analysis"
    inp = {k: pd.read_csv(_need(cov / f"{k}.csv", "coverage")) for k in ("fund", "fund_month", "benchmark", "proxy_check")}
    inp["positions"] = pd.read_parquet(_need(cov / "positions.parquet", "coverage"))
    inp["fee_drag"] = pd.read_csv(_need(met / "fee_drag.csv", "metrics"))
    inp["rolling"] = pd.read_csv(_need(met / "returns_rolling.csv", "metrics"))
    inp["v1_monthly"] = pd.read_csv(_need(met / "active_share_monthly.csv", "metrics"))
    inp["cls"] = pd.read_csv(_need(ana / "fund_classification.csv", "analysis"))
    inp["floor"] = pd.read_csv(_need(ana / "passive_reference.csv", "analysis"))
    inp["universe"] = pd.read_csv(_need(data / "reference" / "universe.csv", "universe"))
    inp["coverage_universe"] = pd.read_csv(_need(data / "reference" / "coverage_universe.csv", "coverage"))
    for k, name in (("inference", "inference"), ("long_window", "long_window"), ("long_comparator", "long_window_comparator")):
        p = ana / f"{name}.csv"
        if strict:
            _need(p, "inference")
        inp[k] = pd.read_csv(p) if p.exists() else None
    inp["ter"] = _ter_means(data / "warehouse.duckdb")
    inp["last_dates"] = _last_dates(data)
    inp["former_names"] = _former_names(data, inp["universe"])
    try:
        inp["key_numbers"] = numbers.key_numbers(numbers.load(ana, met, data / "reference"))
    except numbers.ReportError as e:
        raise PublishError(f"the memo's figures could not be read: {e}") from e
    return inp | _ops(data, strict)


# ---- one fund ------------------------------------------------------------------------------------
def monthly_block(rows: pd.DataFrame, months: list[str]) -> list[dict]:
    """Every month of the window, whether measured, excluded with its reason, or absent from the files held."""
    by = {r.month: r for r in rows.itertuples()}
    out: list[dict[str, Any]] = []
    for m in months:
        r = by.get(m)
        if r is None:
            out.append(dict(month=m, status="missing", active_share=None, reason="No portfolio for this month in the files held"))
        elif r.status == "ok":
            out.append(dict(month=m, status="ok", active_share=r6(r.active_share_main), reason=None))
        else:
            out.append(dict(month=m, status="excluded", active_share=None, reason=text(r.reason) or "No reason recorded"))
    return out


def _stock(r) -> dict:
    return dict(isin=text(r.isin), name=r.display, w_fund=r6(r.w_fund_main), w_index=r6(r.w_bench))


def difference_block(pos: pd.DataFrame) -> dict:
    """What makes the fund differ from its index: the largest weights above and below the index and the largest index
    stocks not held. more_of_index_stocks + outside_index = less_of_held_stocks + not_held = active share."""
    gap = pos.w_fund_main - pos.w_bench
    held, in_index = pos.w_fund_main != 0, pos.w_bench > 0
    order = ["_size", "sec_key"]
    p = pos.assign(_size=-gap.abs())
    pick = lambda mask, by=order: [_stock(r) for r in p[mask].sort_values(by).head(TOP).itertuples()]
    return dict(overweight=pick(gap > 0), underweight=pick(held & (gap < 0)), not_held=pick(~held & in_index),
                totals=dict(more_of_index_stocks=r6(gap[in_index & (gap > 0)].sum()),
                            outside_index=r6(pos.w_fund_main[~in_index & (gap > 0)].sum()),
                            less_of_held_stocks=r6(-gap[held & (gap < 0)].sum()),
                            not_held=r6(pos.w_bench[~held].sum())))


def fees_block(fund_id: str, inp: dict) -> dict:
    fd = inp["fee_drag"].set_index("fund_id").loc[fund_id]
    ter = inp["ter"].set_index(["fund_id", "plan"])
    out = dict(comparator=inp["key_numbers"]["index_fund"], start=config.WINDOW_START.isoformat(),
               end=config.WINDOW_END.isoformat())
    for plan in ("regular", "direct"):
        t, gap = ter.loc[(fund_id, plan)], fd[f"gap_pp_{plan}_vs_bandhan"]
        if abs((t.ter - t.comparator_ter) - gap) > 1e-9 or int(t.n_days) != int(fd[f"days_{plan}_vs_bandhan"]):
            raise PublishError(f"{fund_id} {plan}: TERs in the warehouse do not reproduce the gap in fee_drag.csv; rerun metrics")
        out[plan] = dict(ter=r6(t.ter / 100), comparator_ter=r6(t.comparator_ter / 100), gap=r6(gap / 100),
                         rs_per_lakh=round(float(fd[f"rs_per_lakh_{plan}_vs_bandhan"]), 2), days=int(t.n_days))
    out["all_regular_investors"] = dict(assets_first=AAUM_QUARTER[0], assets_last=AAUM_QUARTER[1],
                                        assets_crore=round(float(fd.regular_aaum_lakh) / 100, 2),
                                        gap_crore_per_year=round(float(fd.annual_cost_rs_crore_at_q4fy26_aaum), 2))
    return out


def _window(row, comparator: str | None, start: str | None, end: str | None, years: float, test) -> dict:
    ok = row.status == "ok"
    why = None if ok else text(getattr(row, "reason", None)) or str(row.status)
    return dict(status="ok" if ok else "not_available", reason=why, comparator=comparator, start=start, end=end,
                years=round(float(years), 2), n_obs=int(row.n_obs), excess=r6(row.excess_ann) if ok else None,
                tracking_error=r6(row.tracking_error) if ok else None,
                fund_return=None, comparator_return=None,
                t=r6(getattr(test, "t_nw", None)), p=r6(getattr(test, "p_nw", None)), q=r6(getattr(test, "q_bh", None)),
                tests=None if test is None or pd.isna(getattr(test, "family_size", math.nan)) else int(test.family_size),
                distinguishable=_flag(getattr(test, "significant_5pct_bh", None)))


def _flag(x) -> bool | None:
    return None if x is None or pd.isna(x) else str(x).strip().lower() == "true"


def returns_block(fund_id: str, inp: dict) -> dict:
    """Return above or below the comparator per plan: 12 and 24 months against the index, and the long window against an
    index fund. The index's own return is not published; the index fund's is, because NAVs are public."""
    rr = inp["rolling"][inp["rolling"].fund_id == fund_id]
    end = config.WINDOW_END.isoformat()
    inf, lw, out = inp["inference"], inp["long_window"], {}
    for plan in ("regular", "direct"):
        p = rr[rr.plan == plan]
        block: dict[str, Any] = {}
        for w, years in (("12m", 1), ("24m", 2)):
            row = next(p[(p.window == w) & (p.month_end == end)].itertuples(), None)
            if row is None:
                raise PublishError(f"{fund_id} {plan} {w}: no row ending {end} in returns_rolling.csv; rerun metrics")
            test = None
            if inf is not None and row.status == "ok":
                test = next(inf[(inf.fund_id == fund_id) & (inf.plan == plan) & (inf.window == w)].itertuples(), None)
            start = (pd.Timestamp(end) - pd.DateOffset(years=years)).date().isoformat()
            block[w] = _window(row, TRI_LABEL, start, end, years, test)
        block["long"] = None
        if lw is not None:
            rows = list(lw[(lw.fund_id == fund_id) & (lw.plan == plan)].itertuples())
            if len(rows) > 1:
                raise PublishError(f"{fund_id} {plan}: long_window.csv has {len(rows)} rows; the page shows one comparator")
            if rows:
                r = rows[0]
                r = r._replace(n_obs=0 if pd.isna(r.n_obs) else r.n_obs, years=0 if pd.isna(r.years) else r.years)
                b = _window(r, text(r.comparator_label), text(r.start), text(r.end), r.years, r if r.status == "ok" else None)
                b["tests"] = None if r.status != "ok" else int((lw[lw.plan == plan].status == "ok").sum())
                if r.status == "ok":
                    b.update(fund_return=r6(r.fund_return_ann), comparator_return=r6(r.comparator_return_ann))
                block["long"] = b
        full = p[(p.window == "12m") & (p.status == "ok")]
        block["rolling_12m"] = dict(windows=len(full), behind=int((full.excess_ann < 0).sum()))
        out[plan] = block
    return out


def portfolio_block(f, monthly: list[dict], pos: pd.DataFrame, latest_row) -> dict:
    ok = [m["active_share"] for m in monthly if m["status"] == "ok"]
    held = pos.w_fund_main != 0
    return dict(month=f.latest_month, active_share=r6(f.active_share_latest),
                overlap=r6(pos[["w_fund_main", "w_bench"]].min(axis=1).sum()),
                active_share_mean=r6(f.active_share_mean), active_share_min=r6(f.active_share_min),
                active_share_max=r6(f.active_share_max), active_share_equity_only=r6(latest_row.active_share_equity_only),
                months=len(ok), out_of_index_weight=r6(f.out_of_index_weight_latest),
                equity_share_of_assets=r6(f.equity_weight_latest), net_assets_crore=round(float(f.nav_lakh_latest) / 100, 2),
                stocks_in_file=int(f.n_holdings_latest), positions=int(held.sum()),
                derivatives_left_out=r6(latest_row.unallocated_derivative_weight))


def label_for(active_share_mean: float, category: str, threshold: float = THRESHOLD_MAIN) -> str | None:
    """Neutral label, large-cap funds only (D-057: the cut-off was derived for them)."""
    if category != LABEL_CATEGORY or pd.isna(active_share_mean):
        return None
    return INDEX_LIKE if active_share_mean < threshold else MORE_ACTIVE


def _check_contract(f, fm: pd.DataFrame, pos: pd.DataFrame) -> None:
    """The three coverage files must tell the same story about a fund before any of it is published."""
    ok = fm[fm.status == "ok"].sort_values("month")
    problems = []
    if fm.month.duplicated().any():
        problems.append("two rows for one month in fund_month.csv")
    if len(ok) != f.months_ok or ok.month.iloc[-1] != f.latest_month:
        problems.append("fund.csv and fund_month.csv disagree on the months")
    elif max(abs(ok.active_share_main.mean() - f.active_share_mean),
             abs(ok.active_share_main.iloc[-1] - f.active_share_latest)) > 1e-6:
        problems.append("fund.csv and fund_month.csv disagree on active share")
    if pos.empty or set(pos.month) != {f.latest_month}:
        problems.append("positions.parquet does not hold the latest month")
    else:
        if abs(pos.w_fund_main.sum() - 1) > 1e-6 or abs(pos.w_bench.sum() - 1) > 1e-6:
            problems.append("weights in positions.parquet do not sum to 1")
        if abs((pos.w_fund_main - pos.w_bench).abs().sum() / 2 - f.active_share_latest) > 1e-6:
            problems.append("positions.parquet does not reproduce the latest active share")
        if pos.sec_key.duplicated().any():
            problems.append("a security appears twice in positions.parquet")
    if problems:
        raise PublishError(f"{f.fund_key}: " + "; ".join(problems) + ". Rerun the coverage step")


def fund_docs(inp: dict) -> list[dict]:
    """One detail document per published fund: every publishable coverage fund, then the V1 large-cap funds for which no
    portfolio was collected (returns and fees only)."""
    cov = inp["fund"]
    pub = cov[cov.publishable.astype(str).str.lower() == "true"]
    uni = inp["universe"]
    uni = uni[(uni.role == "active") & (uni.eligible.astype(str).str.lower() == "true")].set_index("fund_id")
    v1_only = uni[~uni.index.isin(cov.v1_fund_id.dropna())]
    slugs = names.unique_slugs({k: k for k in pub.fund_key} | v1_only.scheme_name.map(fund_label).to_dict())
    pos = inp["positions"].copy()
    pos["display"] = pos.sec_key.map(names.company_names(zip(pos.sec_key, pos["name"])))
    by_fund, by_month = dict(tuple(pos.groupby("fund_key"))), dict(tuple(inp["fund_month"].groupby("fund_key")))
    cls = inp["cls"].set_index("fund_id")
    benchmarks = inp["benchmark"].set_index("benchmark_id").label
    months = month_range(config.HOLDINGS_START.strftime("%Y-%m"), config.WINDOW_END.strftime("%Y-%m"))
    release, docs = config.WINDOW_END.strftime("%Y-%m"), []

    def doc(slug, printed, fund_id, amc, category, benchmark_id, **rest) -> dict:
        return dict(schema_version=SCHEMA_VERSION, release=release, slug=slug, name=names.fund_name(printed),
                    former_names=inp["former_names"].get(fund_id, []), amc=amc,
                    category=category, benchmark_id=benchmark_id, benchmark=benchmarks[benchmark_id], **rest)

    for f in pub.itertuples():
        fm, p = by_month[f.fund_key], by_fund.get(f.fund_key, pos.iloc[:0])
        _check_contract(f, fm, p)
        monthly, latest = monthly_block(fm, months), next(fm[fm.month == f.latest_month].itertuples())
        v1 = f.v1_fund_id if isinstance(f.v1_fund_id, str) and f.v1_fund_id in uni.index else None
        label = label_for(cls.loc[v1].active_share_main_mean, f.category) if v1 else None
        if v1 and label != label_for(f.active_share_mean, f.category):
            raise PublishError(f"{f.fund_key}: the coverage and V1 averages fall on different sides of the label cut-off")
        held = p[p.w_fund_main != 0].sort_values(["w_fund_main", "sec_key"], ascending=[False, True])
        docs.append(doc(slugs[f.fund_key], f.label, v1, f.amc, f.category, f.benchmark_id, label=label,
                        portfolio=portfolio_block(f, monthly, p, latest), monthly=monthly, difference=difference_block(p),
                        holdings=[_stock(r) for r in held.itertuples()],
                        fees=fees_block(v1, inp) if v1 else None, returns=returns_block(v1, inp) if v1 else None,
                        provenance=dict(month=f.latest_month, file=str(latest.source_file), sheet=text(latest.source_sheet),
                                        gap_to_stated_total_lakh=r6(latest.recon_gap_lakh))))
    for fid, u in v1_only.iterrows():
        docs.append(doc(slugs[fid], fund_label(u.scheme_name), fid, u.amc, LABEL_CATEGORY, "nifty100", label=None, portfolio=None,
                        monthly=[], difference=None, holdings=[], fees=fees_block(fid, inp), returns=returns_block(fid, inp),
                        provenance=None))
    return sorted(docs, key=lambda d: d["slug"])


# ---- the release -----------------------------------------------------------------------------------
def _stats(values: list[float]) -> dict:
    s = pd.Series(values)
    return dict(min=r6(s.min()), median=r6(s.median()), max=r6(s.max()))


def category_table(docs: list[dict]) -> list[dict]:
    out = []
    for c in sorted({d["category"] for d in docs}, key=lambda c: (CATEGORY_ORDER.index(c) if c in CATEGORY_ORDER else 99, c)):
        g = [d for d in docs if d["category"] == c]
        p = [d["portfolio"] for d in g if d["portfolio"]]
        ids = {d["benchmark_id"] for d in g}
        if len(ids) != 1:
            raise PublishError(f"category {c} is compared with more than one index: {sorted(ids)}")
        out.append(dict(category=c, benchmark_id=ids.pop(), funds=len(p), funds_without_portfolio=len(g) - len(p),
                        active_share_latest=_stats([x["active_share"] for x in p]),
                        active_share_mean=_stats([x["active_share_mean"] for x in p])))
    return out


def index_fund_name(printed: str) -> str:
    """'BANDHAN NIFTY 100 INDEX FUND' -> 'Bandhan Nifty 100 Index Fund', spelled as the memo spells it."""
    return fund_label(printed.strip()).replace("NIFTY", "Nifty")


def plain_rule(text: str) -> str:
    """The coverage step's rule text without this project's own shorthand."""
    return text.replace("on disk", "in the files held").replace("The version 1 proxy: the", "The")


def benchmark_table(inp: dict) -> list[dict]:
    """How each index's weights were built, and how far apart real index funds of that index are: the measurement error
    that comes from using a fund's portfolio instead of the index provider's file."""
    out = []
    for b in inp["benchmark"].sort_values("benchmark_id").itertuples():
        x = inp["proxy_check"][inp["proxy_check"].benchmark_id == b.benchmark_id]
        check = None
        if len(x):
            top = x.sort_values(["active_share_between", "month", "index_fund_a", "index_fund_b"],
                                ascending=[False, True, True, True]).iloc[0]
            check = dict(pairs=int(x.groupby(["index_fund_a", "index_fund_b"]).ngroups), months=int(x.month.nunique()),
                         largest=r6(top.active_share_between), month=top.month,
                         funds=[index_fund_name(top.index_fund_a), index_fund_name(top.index_fund_b)])
        out.append(dict(benchmark_id=b.benchmark_id, label=b.label, categories=[c.strip() for c in b.categories.split(";")],
                        built_from=[index_fund_name(s) for s in b.built_from.split(";")],
                        rule=plain_rule(b.rule),
                        months=int(b.months), constituents=int(b.n_constituents_latest), check=check))
    return out


def v1_check(inp: dict) -> dict:
    """The large-cap funds are measured twice, by V1 and by the coverage step. Stop if they drift apart."""
    ids = inp["fund"].dropna(subset=["v1_fund_id"])[["fund_key", "v1_fund_id"]]
    fm = inp["fund_month"][inp["fund_month"].status == "ok"].merge(ids, on="fund_key")
    j = fm.merge(inp["v1_monthly"], left_on=["v1_fund_id", "month"], right_on=["fund_id", "month"], suffixes=("", "_v1"))
    gap = (j.active_share_main - j.active_share_main_v1).abs()
    if j.empty:
        raise PublishError("coverage and V1 have no large-cap fund-month in common")
    if gap.max() > V1_TOLERANCE:
        w = j.loc[gap.idxmax()]
        raise PublishError("coverage and V1 disagree on large-cap active share: "
                           f"{w.fund_key} {w.month} differs by {gap.max():.4f}")
    return dict(funds=int(j.fund_key.nunique()), fund_months=len(j), largest_difference=r6(gap.max()))


def exclusions(inp: dict, slugs: dict[str, str]) -> dict:
    """Every fund-month found but not used, grouped by fund and reason, and every fund not published. Nothing is dropped
    without a line here."""
    cov = inp["fund"].set_index("fund_key")
    ex = inp["fund_month"][inp["fund_month"].status != "ok"]
    months = []
    for (k, why), g in ex.assign(reason=ex.reason.map(lambda r: text(r) or "No reason recorded")).groupby(["fund_key", "reason"]):
        label = cov.label[k] if k in cov.index else fund_label(g.scheme_name.iloc[0])
        months.append(dict(name=names.fund_name(label), slug=slugs.get(k), category=g.category.iloc[0], reason=why,
                           months=sorted(g.month.astype(str))))
    hidden = cov[cov.publishable.astype(str).str.lower() != "true"]
    funds = [dict(name=names.fund_name(f.label), amc=f.amc, category=f.category,
                  reason=text(f.not_publishable_reason) or "No reason recorded") for f in hidden.itertuples()]
    uni = inp["universe"]
    for u in uni[(uni.role == "active") & (uni.eligible.astype(str).str.lower() != "true")].itertuples():
        if u.fund_id not in set(cov.v1_fund_id.dropna()):
            funds.append(dict(name=names.fund_name(fund_label(u.scheme_name)), amc=u.amc, category=LABEL_CATEGORY,
                              reason=EXCLUSION_TEXT.get(u.exclusion_reason, str(u.exclusion_reason))))
    return dict(fund_months=sorted(months, key=lambda r: (r["name"], r["months"])), funds=sorted(funds, key=lambda r: r["name"]))


def headline(inp: dict, docs: list[dict]) -> dict:
    """Large-cap figures the memo also quotes, read from src.report.numbers so the site and the memo print the same digits."""
    k = inp["key_numbers"]
    n = lambda name: float(k[name].replace(numbers.MINUS, "-").replace("+", "").replace(",", ""))
    frac = lambda name: round(n(name) / 100, 6)
    lc = [d for d in docs if d["category"] == LABEL_CATEGORY and d["returns"] and d["portfolio"]]
    tests = [d["returns"]["regular"]["24m"]["distinguishable"] for d in lc]
    return dict(funds=int(n("n_classified")), index_like=int(n("n_low")), more_active=int(n("n_active")),
                category_assets_covered=frac("classified_aaum_share"), index_like_share_of_assets=frac("low_aaum_share"),
                index_like_fee_gap_min=frac("low_fee_min"), index_like_fee_gap_max=frac("low_fee_max"),
                index_like_fee_gap_mean=frac("low_fee_mean"), index_like_fee_gap_crore_per_year=int(n("low_cr")),
                index_like_ahead_24m=sum(d["returns"]["regular"]["24m"]["excess"] > 0 for d in lc if d["label"] == INDEX_LIKE),
                index_like_behind_12m=int(n("low_neg12")),
                distinguishable_24m=None if None in tests else sum(tests),
                index_fund=k["index_fund"], index_fund_ter_regular=frac("index_ter_reg"))


def limitations(benchmarks: list[dict], docs: list[dict], inp: dict) -> list[str]:
    worst = max(b["check"]["largest"] for b in benchmarks if b["check"])
    houses = len({d["amc"] for d in docs if d["portfolio"]})
    windows = [d["returns"]["regular"] for d in docs if d["returns"]]
    long = max((w["long"]["years"] for w in windows if w["long"] and w["long"]["status"] == "ok"), default=None)
    longer = f", and {long:g} where fund and index fund have existed for long enough" if long else ""
    out = numbers.not_covered(inp["coverage_universe"], inp["fund"])
    lag: dict[str, Any] = {} if inp["long_comparator"] is None else {r.plan: r for r in inp["long_comparator"].itertuples()}
    own_costs = []
    if long and lag and max(r.comparator_excess_ann for r in lag.values()) < 0:
        behind = {plan: numbers.num(-r.comparator_excess_ann * 100) for plan, r in lag.items()}
        own_costs = [
            f"The {long:g}-year comparison is with the {lag['regular'].comparator_label}, not with the index. That fund "
            f"itself finished {behind['regular']} percentage points a year behind the index in its regular plan and "
            f"{behind['direct']} in its direct plan over the last {lag['regular'].years:g} years. A fund ahead of it by less "
            "than that was probably not ahead of the index. Funds that closed or merged before the study are missing, which "
            "makes the group look better than it was."]
    return [
        "Index weights come from the published portfolios of index funds, not from the index provider. Two index funds that "
        f"track the same index differ by at most {numbers.pct(worst, 2)} percentage points of active share in any month held.",
        "Portfolios are month-end snapshots. Trades inside a month cannot be seen.",
        "Every fund in a category is compared with the same index, even when the fund itself names a different benchmark.",
        f"Portfolios come from {houses} fund houses. {out['funds']} equity funds in these categories are missing: "
        f"{out['other_houses']} because no file of their fund house has been collected, and {out['same_houses']} because only "
        f"the large-cap fund's file has ({out['part_houses']} house{'' if out['part_houses'] == 1 else 's'}).",
        "The large-cap funds with portfolios are the largest ones, chosen by their assets inside the period measured. That "
        "favours funds that had done well, so their returns do not describe the whole category.",
        "Fees and returns have been collected for large-cap funds only.",
        "The index-like label exists for large-cap funds only, because its cut-off was found in their data.",
        "Futures count as the stock behind them. Options are left out, because a month-end file does not show their exposure.",
        f"Returns cover {max(w['24m']['years'] for w in windows):g} years{longer}. That is short: most differences of the size "
        "seen here cannot be told apart from chance.",
        *own_costs,
        "The figures describe the past. Nothing here shows that a fund close to its index will do better or worse than one far "
        "from it.",
    ]


def sources(inp: dict) -> list[dict]:
    d, ok = inp["last_dates"], inp["fund_month"][inp["fund_month"].status == "ok"]
    row = lambda name, used_for, last, url: dict(name=name, used_for=used_for, last=last, url=url)
    return [
        row("Monthly portfolio disclosures, fund house websites", "What each fund holds", str(ok.month.max()), None),
        row("Monthly portfolios of index funds, fund house websites", "Index weights", str(inp["proxy_check"].month.max()), None),
        row("Daily NAVs, mfapi.in", "Fund returns", d["nav"], "https://www.mfapi.in/"),
        row("Total expense ratios, AMFI", "Fees", d["ter"], "https://www.amfiindia.com/ter-of-mf-schemes"),
        row("Scheme list, AMFI", "Fund names, categories and codes", d["amfi"], "https://www.amfiindia.com/"),
        row("Nifty 100 Total Returns Index, NSE Indices", "Index returns for large-cap funds. Its values are not published here",
            d["tri"], "https://www.niftyindices.com/"),
    ]


def gates_block(gates: dict | None) -> dict:
    if gates is None:
        return dict(status="not_run", checks=[])
    num = lambda v: v if v is None or isinstance(v, (int, bool)) else r6(v)
    checks = [dict(id=g["id"], label=g["label"], status=g["status"], detail=text(g.get("detail")), value=num(g.get("value")),
                   limit=num(g.get("limit"))) for g in gates["gates"]]
    return dict(status=gates["status"], checks=checks)


def meta_doc(inp: dict, docs: list[dict], built_at: str) -> dict:
    months = month_range(config.HOLDINGS_START.strftime("%Y-%m"), config.WINDOW_END.strftime("%Y-%m"))
    release = months[-1]
    nxt = str(pd.Period(release, freq="M") + 1)
    fm, bench, cls = inp["fund_month"], benchmark_table(inp), inp["cls"]
    slugs = {k: names.slug_for(k) for k in inp["fund"].fund_key[inp["fund"].publishable.astype(str).str.lower() == "true"]}
    return dict(
        schema_version=SCHEMA_VERSION, name=NAME, release=release, as_of=config.WINDOW_END.isoformat(), built_at=built_at,
        next_release=dict(month=nxt, due=due_date(nxt).isoformat()),
        windows=dict(holdings=dict(first=months[0], last=release, months=len(months)),
                     returns=dict(start=config.WINDOW_START.isoformat(), end=config.WINDOW_END.isoformat(),
                                  months=(config.WINDOW_END.year - config.WINDOW_START.year) * 12
                                  + config.WINDOW_END.month - config.WINDOW_START.month + 1)),
        counts=dict(funds=len(docs), with_portfolio=sum(d["portfolio"] is not None for d in docs),
                    with_fees_and_returns=sum(d["fees"] is not None for d in docs), fund_houses=len({d["amc"] for d in docs}),
                    fund_months_used=sum(d["portfolio"]["months"] for d in docs if d["portfolio"]),
                    fund_months_of_funds_not_published=int(((fm.status == "ok") & ~fm.fund_key.isin(list(slugs))).sum()),
                    fund_months_excluded=int((fm.status != "ok").sum())),
        label=dict(category=LABEL_CATEGORY, cut_off=r6(cls.threshold_main.iloc[0]),
                   same_groups_from=r6(cls.stable_band_low.iloc[0]), same_groups_to=r6(cls.stable_band_high.iloc[0]),
                   nifty50_etf_active_share=r6(inp["floor"].nifty50_etf_as.mean()),
                   rule_only_active_share=r6(inp["floor"].index_plus_sleeve_as.mean())),
        headline=headline(inp, docs), categories=category_table(docs), benchmarks=bench, sources=sources(inp),
        checks=gates_block(inp["gates"]), measured_twice=v1_check(inp), limitations=limitations(bench, docs, inp),
        exclusions=exclusions(inp, slugs))


# ---- writing -----------------------------------------------------------------------------------------
def bundle(inp: dict, built_at: str) -> dict[str, str]:
    """Relative path -> file text for every file except the manifest."""
    docs = fund_docs(inp)
    head = dict(schema_version=SCHEMA_VERSION, release=config.WINDOW_END.strftime("%Y-%m"))
    files = {"meta.json": dumps(meta_doc(inp, docs, built_at)),
             "funds.json": dumps(head | dict(funds=[verify.summary(d) for d in docs]))}
    return files | {f"funds/{d['slug']}.json": dumps(d) for d in docs}


def manifest(files: dict[str, str], inputs: dict | None) -> str:
    rows = [dict(path=p, sha256=hashlib.sha256(t.encode("utf-8")).hexdigest(), bytes=len(t.encode("utf-8")))
            for p, t in sorted(files.items())]
    raw = dict(files=inputs["n_files"], combined_sha256=inputs["combined_sha256"]) if inputs else None
    return dumps(dict(schema_version=SCHEMA_VERSION, release=config.WINDOW_END.strftime("%Y-%m"), code_sha256=code_sha256(),
                      inputs=raw, files=rows))


def _kept_timestamp(files: dict[str, str], out: Path) -> str | None:
    """built_at of the bundle on disk if everything else in it is identical to the new files, else None."""
    try:
        old = json.loads((out / "meta.json").read_text(encoding="utf-8"))
        same = old | dict(built_at="") == json.loads(files["meta.json"]) | dict(built_at="")
        same = same and all((out / p).read_text(encoding="utf-8") == t for p, t in files.items() if p != "meta.json")
        return old["built_at"] if same else None
    except (OSError, ValueError, KeyError):
        return None


def write(files: dict[str, str], out: Path) -> None:
    """Replace the bundle in one move, so a failed build never leaves a half-written one. The old folder is moved aside, not
    emptied: Windows refuses that move as a whole while a file in it is open, and the old bundle then stays complete."""
    out.parent.mkdir(parents=True, exist_ok=True)
    aside = out.with_name(f".{out.name}-old")
    tmp = Path(tempfile.mkdtemp(prefix=".publish-", dir=out.parent))
    try:
        for p, t in files.items():
            (tmp / p).parent.mkdir(parents=True, exist_ok=True)
            (tmp / p).write_text(t, encoding="utf-8", newline="\n")
        problems = verify.check(tmp, allow_unchecked=True)
        if problems:
            raise PublishError("the new bundle failed its own checks:\n  " + "\n  ".join(problems[:20]))
        tmp.chmod(0o755)
        shutil.rmtree(aside, ignore_errors=True)
        if out.exists():
            try:
                out.replace(aside)
            except OSError as e:
                raise PublishError(f"{out} is in use by another program ({e}). Close it and publish again; the published "
                                   "files are unchanged") from e
        try:
            tmp.replace(out)
        except OSError:
            if aside.exists():
                aside.replace(out)
            raise
        shutil.rmtree(aside, ignore_errors=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run(out: Path = OUT, data: Path = config.DATA, strict: bool = True) -> Path:
    if strict:                          # judged now: an older gates.json says nothing about the files on disk today
        from src.ops import gates
        if gates.run():
            raise PublishError("a release check failed, so nothing was published")
    inp = load_inputs(data, strict)
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    files = bundle(inp, stamp)
    kept = _kept_timestamp(files, out)
    if kept:
        files["meta.json"] = dumps(json.loads(files["meta.json"]) | dict(built_at=kept))
    files["manifest.json"] = manifest(files, inp["inputs"])
    write(files, out)
    size = sum(len(t.encode("utf-8")) for t in files.values())
    print(f"publish -> {out}: {len(files)} files, {size / 1024:,.0f} KB, release {config.WINDOW_END:%Y-%m}, "
          f"checks {'passed' if inp['gates'] else 'NOT RUN'}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the website's data files from the pipeline's outputs.")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--allow-unchecked", action="store_true", help="build a preview without release checks or inference outputs")
    a = ap.parse_args(argv)
    try:
        run(a.out, strict=not a.allow_unchecked)
    except (PublishError, names.PublishNameError) as e:
        print(f"publish failed: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
