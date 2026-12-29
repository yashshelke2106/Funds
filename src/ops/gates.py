"""Release gates: nine checks between a finished build and publishing it. Writes data/ops/gates.json (spec 5.4).

    python run_pipeline.py gates        exit code 1 if any gate fails

Each gate reads the build's own output files and returns pass, warn or fail with the number it judged and its limit. A
gate that cannot be evaluated, because a file is missing or not as expected, fails and says why. It never passes by
default. The release fails if any gate fails; a warning is for a person to read and does not block.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass

import pandas as pd

from src import config
from src.ops import filed, inputs, scope
from src.ops.runlog import git, now, write_json
from src.ops.scope import is_true
from src.ops.steps import BUILD_STEPS
from src.quality.holdings_checks import RECON_TOL_LAKH

MIN_ASSET_COVERAGE = 0.95   # share of eligible regular-plan assets with holdings (D-032)
MIN_TER_COVERAGE = 0.99
MAX_PROXY_TE = 0.0010       # 0.10% a year
TER_FILL_DAYS = 3           # gaps up to 3 days are filled (D-030), so the last value may be that old
MIN_COVERAGE_MONTHS = 9     # spec 5.2: months a published fund needs
V1_TOL = 1e-9
MOVED_AS = 0.05             # change in mean active share worth reporting
MAX_MOVED_SHARE = 0.25
LABELS = {"closet": "index_like", "closet_underperforming": "index_like", "truly_active": "more_active"}  # as published
FULL_BUILD = f"run the full build: python run_pipeline.py --release {config.RELEASE} --offline"


@dataclass
class Result:
    status: str                     # pass | warn | fail
    detail: str
    value: float | None = None
    limit: float | None = None


def verdict(ok: bool, detail: str, value=None, limit=None, warn: bool = False) -> Result:
    return Result("fail" if not ok else "warn" if warn else "pass", detail, value, limit)


def table(rel: str) -> pd.DataFrame:
    p = config.DATA / rel
    return pd.read_parquet(p) if p.suffix == ".parquet" else pd.read_csv(p)


def few(items, n: int = 5) -> str:
    items = [str(i) for i in items]
    return ", ".join(items[:n]) + (f" and {len(items) - n} more" if len(items) > n else "")


def filed_after_build() -> list[str]:
    """Portfolio files for this window that are on disk now but that the build never read."""
    read = {f["path"] for f in json.loads((config.OPS / inputs.MANIFEST).read_text(encoding="utf-8"))["files"]}
    t = filed.table()
    here = {p.relative_to(config.ROOT).as_posix() for p in t.path[t.month.isin(scope.months())]}
    return [f"portfolio filed after the build: {p}" for p in sorted(here - read)]


# ---- the gates --------------------------------------------------------------------------------------------------
def g1_build() -> Result:
    run = json.loads((config.OPS / "run.json").read_text(encoding="utf-8"))
    done = {s["step"]: s["status"] for s in run["steps"]}
    problems = []
    if run["release"] != config.RELEASE:
        problems.append(f"the last run built {run['release']}, not {config.RELEASE}")
    if failed := [s for s, st in done.items() if st != "pass"]:
        problems.append(f"failed: {few(failed)}")
    if missing := [s for s in BUILD_STEPS if s not in done]:
        problems.append(f"not in the last run: {few(missing, 15)}")
    if not problems:                # only a complete build has a list of inputs worth comparing
        problems += inputs.changes_since_build() + filed_after_build()
    passed = sum(st == "pass" for s, st in done.items() if s in BUILD_STEPS)
    if problems:
        return Result("fail", "; ".join(problems) + f"; {FULL_BUILD}", passed, len(BUILD_STEPS))
    head = git("rev-parse", "HEAD")
    notes = (["code had uncommitted changes when it ran"] if run["git_dirty"] else []) + (
        [f"built on commit {str(run['git_sha'])[:7]}, now at {str(head)[:7]}"] if run["git_sha"] != head else [])
    return verdict(True, "; ".join(["all build steps passed and the inputs are unchanged"] + notes), passed,
                   len(BUILD_STEPS), warn=bool(notes))


def g2_quality() -> Result:
    found = []
    for name in ("holdings_issues", "nav_issues", "nav_crosscheck_issues"):
        t = table(f"quality/{name}.csv")
        found += [f"{name}: {c}" for c in t.loc[t.severity == "fail", "check"]]
    return verdict(not found, few(found) or "no failed data-quality check", len(found), 0)


def g3_holdings() -> Result:
    meta = table("interim/portfolio_meta.parquet").set_index(["fund_id", "month"])
    funds, months = scope.needed_funds(), scope.months()
    n_head = int((funds.role == "headline").sum())
    want = [(f, m) for f in funds.fund_id for m in months]
    missing = [f"{f} {m}" for f, m in want if (f, m) not in meta.index]
    have = meta.loc[[k for k in want if k in meta.index]]
    gap = (have.equity_mv_sum_lakh - have.reported_equity_total_lakh).abs()
    off = [f"{f} {m}" for f, m in have.index[~(gap <= RECON_TOL_LAKH)]]        # no stated total counts as not reconciled
    detail = (f"{n_head} headline funds x {len(months)} months, plus benchmark and reference portfolios, all present and "
              f"within Rs {RECON_TOL_LAKH:.0f} lakh of their files")
    if missing or off:
        detail = "; ".join(([f"missing: {few(missing)}"] if missing else []) + ([f"do not reconcile: {few(off)}"] if off else []))
    return verdict(n_head > 0 and not missing and not off, detail, len(missing) + len(off), 0)


def g4_assets() -> Result:
    f = table("metrics/fund_summary.csv")
    f = f[(f.role == "active") & is_true(f.eligible)]
    held = f.months_with_holdings.fillna(0) >= len(scope.months())
    share = float(f.regular_aaum_lakh[held].sum() / f.regular_aaum_lakh.sum())
    unknown = int(f.regular_aaum_lakh.isna().sum())
    note = f"; {unknown} eligible funds have no asset figure" if unknown else ""
    return verdict(share >= MIN_ASSET_COVERAGE, f"{int(held.sum())} of {len(f)} eligible funds have holdings for every month and "
                   f"hold {share:.1%} of regular-plan assets{note}", share, MIN_ASSET_COVERAGE, warn=bool(unknown))


def last_trading_day(nav: pd.DataFrame, codes: set[int]) -> pd.Timestamp:
    """Last weekday of the window on which most schemes published a NAV. 31 March is skipped: funds publish a year-end
    NAV then even when the market is closed (D-014)."""
    d = pd.to_datetime(nav.nav_date)
    x = nav[nav.scheme_code.isin(codes) & (d <= pd.Timestamp(config.WINDOW_END)) & (d.dt.weekday < 5)
            & ~((d.dt.month == 3) & (d.dt.day == 31))]
    n = x.groupby("nav_date").scheme_code.nunique()
    return pd.Timestamp(n[n >= len(codes) / 2].index.max())


def g5_reach() -> Result:
    uni = table("reference/universe.csv")
    uni = uni[is_true(uni.eligible)]
    codes = set(uni.direct_code) | set(uni.regular_code)
    nav, tri, ter = (table(f"interim/{n}.parquet") for n in ("nav", "benchmark_tri", "ter_daily"))
    cov = table("quality/ter_coverage.csv").status.value_counts()
    last, problems = last_trading_day(nav, codes), []
    tri_end = pd.to_datetime(tri.date).max()
    if tri_end < last:
        problems.append(f"TRI ends {tri_end.date()}, the last trading day is {last.date()}")
    nav_end = pd.to_datetime(nav.nav_date).groupby(nav.scheme_code).max().reindex(sorted(codes))
    if late := [c for c, d in nav_end.items() if not d >= last]:
        problems.append(f"NAV ends early for schemes {few(late)}")
    ter_end = pd.to_datetime(ter.ter_date).groupby([ter.fund_id, ter.plan]).max()
    need = pd.Timestamp(config.WINDOW_END) - pd.Timedelta(days=TER_FILL_DAYS)
    if late := [f"{f} {p}" for f in uni.fund_id for p in ("regular", "direct") if not ter_end.get((f, p), pd.NaT) >= need]:
        problems.append(f"TER ends early for {few(late)}")
    n, complete, partial = int(cov.sum()), int(cov.get("complete", 0)), int(cov.get("partial", 0))
    share = (complete + partial) / n
    if share < MIN_TER_COVERAGE:
        problems.append(f"TER covers only {share:.1%} of fund-plan-months")
    counts = f"TER months: {complete:,} complete, {partial:,} partial, {n - complete - partial:,} missing"
    return verdict(not problems, "; ".join(problems + [counts]) if problems else f"all reach {last.date()}; {counts}",
                   share, MIN_TER_COVERAGE, warn=complete / n < MIN_TER_COVERAGE)


def g6_proxy() -> Result:
    p = table("reference/benchmark_proxy_selection.csv")
    sel = p[is_true(p.selected_as_weight_proxy)]
    if len(sel) != 1:
        return Result("fail", f"{len(sel)} index funds are selected as the benchmark proxy, expected one", None, MAX_PROXY_TE)
    te = float(sel.tracking_error_ann.iloc[0])
    return verdict(te <= MAX_PROXY_TE, f"{sel.fund_id.iloc[0]} tracks the Nifty 100 TRI within {te:.3%} a year", te, MAX_PROXY_TE)


def g7_bounds() -> Result:
    """0 <= active share <= 1, and never below the weight held outside the index (D-057)."""
    d = table("analysis/monthly_decomposition.csv")
    sets = [d[["fund_id", "month", "active_share", "out_of_index_weight"]]]
    m = table("metrics/active_share_monthly.csv")
    sets += [m[["fund_id", "month", c]].rename(columns={c: "active_share"}).assign(out_of_index_weight=0.0)
             for c in ("active_share_main", "active_share_equity_only")]
    if (config.DATA / "coverage" / "fund_month.csv").exists():
        c = table("coverage/fund_month.csv")
        c = c[c.status == "ok"].rename(columns={"fund_key": "fund_id", "active_share_main": "active_share"})
        sets.append(c[sets[0].columns])
    a = pd.concat(sets, ignore_index=True)
    ok = a.active_share.between(0, 1) & (a.active_share >= a.out_of_index_weight - V1_TOL)
    bad = a[~ok]
    detail = f"impossible active share: {few(bad.fund_id + ' ' + bad.month)}" if len(bad) else f"{len(a):,} active shares checked"
    return verdict(len(a) > 0 and bad.empty, detail, len(bad), 0)


def g8_coverage() -> Result:
    fund, fm = table("coverage/fund.csv"), table("coverage/fund_month.csv")
    ok = fm[fm.status == "ok"].groupby("fund_key").month.agg(["nunique", "max"])
    pub = fund[is_true(fund.publishable)]
    earliest = str(pd.Period(config.RELEASE, "M") - 1)
    enough = ok.index[(ok["nunique"] >= MIN_COVERAGE_MONTHS) & (ok["max"] >= earliest)]
    thin = sorted(set(pub.fund_key) - set(enough))
    problems = [f"published without enough recent months: {few(thin)}"] if thin or pub.empty else []

    v1 = table("metrics/active_share_monthly.csv")
    head = scope.needed_funds().query("role == 'headline'").fund_id
    v1 = v1[v1.fund_id.isin(head)]
    mine = fm[fm.status == "ok"].merge(fund.loc[fund.v1_fund_id.notna(), ["fund_key", "v1_fund_id"]], on="fund_key")
    j = v1.merge(mine, left_on=["fund_id", "month"], right_on=["v1_fund_id", "month"], how="left", suffixes=("", "_cov"))
    lost = j[j.fund_key.isna()]
    if len(lost) or len(j) != len(v1):
        problems.append(f"no single matching coverage row for {few(lost.fund_id + ' ' + lost.month) or 'every V1 fund-month'}")
    diff = max(float((j[c] - j[f"{c}_cov"]).abs().max()) for c in ("active_share_main", "active_share_equity_only"))
    if not diff <= V1_TOL:
        problems.append(f"coverage differs from the V1 active shares by up to {diff:.2g}")
    good = f"{len(pub)} funds publishable; {v1.fund_id.nunique()} V1 funds match on {len(j)} fund-months"
    return verdict(not problems, "; ".join(problems) or good, diff, V1_TOL)


def g9_moves() -> Result:
    """Against the release now on the site: which funds changed label, or moved more than 0.05 in mean active share."""
    path = config.ROOT / "site" / "data" / "v1" / "funds.json"
    if not path.exists():
        return Result("pass", "nothing published yet, so there is no earlier release to compare with", 0, MAX_MOVED_SHARE)
    old = json.loads(path.read_text(encoding="utf-8"))
    if old["release"] >= config.RELEASE:
        newer = old["release"] > config.RELEASE
        return Result("warn" if newer else "pass", f"the site holds {old['release']}" + (
            ", which is newer: publishing would take it back" if newer else ", this same release"), 0, MAX_MOVED_SHARE)
    from src.publish.names import slug_for      # the site knows a fund only by this name (workstream C)
    cov = table("coverage/fund.csv")
    cls = table("analysis/fund_classification.csv").set_index("fund_id").class_main.map(LABELS)
    new = {slug_for(r.fund_key): (cls.get(r.v1_fund_id), r.active_share_mean) for r in cov[is_true(cov.publishable)].itertuples()}
    was = {f["slug"]: (f["label"], f["portfolio"]["active_share_mean"]) for f in old["funds"] if f["portfolio"]}
    moved = []
    for k in sorted(set(was) & set(new)):
        (l0, a0), (l1, a1) = was[k], new[k]
        if l0 != (l1 if pd.notna(l1) else None):
            moved.append(f"{k} {l0} -> {l1}")
        elif not abs(a1 - a0) <= MOVED_AS:
            moved.append(f"{k} {a0:.2f} -> {a1:.2f}")
    n, gone = len(set(was) & set(new)), sorted(set(was) - set(new))
    share = len(moved) / n if n else 1.0
    detail = f"compared with {old['release']}: {len(moved)} of {n} funds moved" + (f" ({few(moved, 20)})" if moved else "")
    detail += f"; no longer published: {few(gone, 20)}" if gone else ""
    return verdict(share <= MAX_MOVED_SHARE, detail, share, MAX_MOVED_SHARE, warn=bool(moved or gone))


GATES = [("G1", "Every build step passed, on this release and these inputs", g1_build),
         ("G2", "No failed data-quality check", g2_quality),
         ("G3", "Every needed fund-month is present and adds up to its file", g3_holdings),
         ("G4", "Funds with holdings cover the category's assets", g4_assets),
         ("G5", "NAV, TRI and TER reach the end of the window", g5_reach),
         ("G6", "The benchmark proxy tracks the index", g6_proxy),
         ("G7", "Every active share is possible", g7_bounds),
         ("G8", "Coverage funds have enough months and match V1", g8_coverage),
         ("G9", "Changes since the published release", g9_moves)]


def evaluate(check) -> Result:
    try:
        return check()
    except FileNotFoundError as e:
        why = f"missing input: {e.filename or e}"
    except Exception as e:                      # noqa: BLE001 - whatever stops a check must block the release
        why = f"could not be checked: {type(e).__name__}: {e}"
    return Result("fail", why.replace(f"{config.ROOT}{os.sep}", ""))     # gates.json may be published: no local paths


def run() -> int:
    rows = [{"id": i, "label": label, **asdict(evaluate(check))} for i, label, check in GATES]
    failed = [r["id"] for r in rows if r["status"] == "fail"]
    write_json(config.OPS / "gates.json", {"release": config.RELEASE, "status": "fail" if failed else "pass",
                                           "checked_at": now(), "gates": rows})
    for r in rows:
        print(f"{r['id']} {r['status']:<4}  {r['label']}: {r['detail']}")
    print(f"release {config.RELEASE}: " + (f"FAIL ({', '.join(failed)})" if failed else "PASS"))
    return 1 if failed else 0
