"""Is a fund's excess return more than noise? One test per eligible active fund, plan and window.

V1 quotes an approximate t-statistic, information ratio x sqrt(years) (D-059). It treats daily excess returns as
independent and makes no allowance for testing many funds at once. This step fixes both.

  series   daily excess return vs the Nifty 100 TRI (D-013) from marts.fund_daily. A return that spans a day with no
           NAV stays one observation, as in V1 (D-014).
  window   12m and 24m to config.WINDOW_END, with V1's full-window rule (src/metrics/compute.py, D-056). A fund that
           does not cover the window keeps its row, without a test.
  t_nw     mean / sqrt(V / n). V is the Newey-West long-run variance g0 + 2 * sum_{j=1..L} (1 - j / (L + 1)) * g_j,
           where g_j = sum_t e_t * e_{t-j} / n, e is the deviation from the mean and L = floor(4 * (n / 100)^(2/9)).
  p_nw     two-sided, standard normal: the statistic is a large-sample one, and every window has over 200 returns.
  q_bh     Benjamini-Hochberg q-value within one family: every eligible active fund with a full window, same plan,
           same window. The two plans hold one portfolio, so pooling them would count each fund twice.

excess_ann_arith is mean x 252, the quantity the t-statistic is about. V1's excess_ann is a difference of compounded
returns, so the two differ a little and can differ in sign when both are close to zero.
Output: data/analysis/inference.csv.
"""
from __future__ import annotations

import math
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from src import config
from src.metrics.compute import MIN_OBS, WINDOWS
from src.metrics.core import TRADING_DAYS, MetricInputError

OUT = config.DATA / "analysis"
DB = config.DATA / "warehouse.duckdb"
PLANS = ("regular", "direct")
ALPHA = 0.05
Z_ALPHA = 1.959963984540054                     # |t| at which the two-sided normal p-value is 0.05
START_SLACK = pd.Timedelta(days=7)              # V1: the first return must fall within a week of the window start
COLS = ["fund_id", "plan", "window", "n_obs", "mean_daily_excess", "excess_ann_arith", "nw_lags", "t_nw", "p_nw", "q_bh",
        "significant_5pct_bh", "family", "family_size"]


# ---- statistics ------------------------------------------------------------------------------
def newey_west_lags(n: int) -> int:
    """floor(4 * (n / 100)^(2/9)): 4 lags for 12 months of daily returns, 5 for 24 months, 6 for five years."""
    return math.floor(4 * (n / 100) ** (2 / 9))


def newey_west_t(x, lags: int | None = None) -> tuple[float, float]:
    """(t, two-sided p) for the hypothesis that the mean of x is zero, allowing for autocorrelation up to `lags`.

    By hand, x = (3, 1, 2, -2): mean 1, e = (2, 0, 1, -3), g0 = (4 + 0 + 1 + 9) / 4 = 3.5,
    g1 = (0*2 + 1*0 - 3*1) / 4 = -0.75. One lag: V = 3.5 + 2 * (1 - 1/2) * (-0.75) = 2.75, so
    t = 1 / sqrt(2.75 / 4) = 1.206045. No lags: V = g0 and t = 1 / sqrt(3.5 / 4) = 1.069045, the ordinary
    t-statistic with n in place of n - 1 in the variance."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if n < 2 or not np.isfinite(x).all() or x.min() == x.max():
        raise MetricInputError(f"a t-statistic needs at least 2 finite, varying observations; got {n}")
    lags = newey_west_lags(n) if lags is None else lags
    if not 0 <= lags < n:
        raise MetricInputError(f"lags must be between 0 and {n - 1}, got {lags}")
    mean = math.fsum(x) / n
    e = x - mean
    v = math.fsum(e * e) / n
    for j in range(1, lags + 1):
        v += 2 * (1 - j / (lags + 1)) * math.fsum(e[j:] * e[:-j]) / n
    t = mean / math.sqrt(v / n)
    return t, math.erfc(abs(t) / math.sqrt(2))


def benjamini_hochberg(p) -> np.ndarray:
    """q-values in the order given: q of the i-th smallest p is the minimum over j >= i of p_(j) * m / j, capped at 1.
    Calling every q <= 0.05 significant keeps the expected share of false calls among them at 5% or less.

    By hand, p = (.010, .013, .014, .190, .350): p * m / rank = .0500, .0325, .0233, .2375, .3500. Taking the minimum
    from the right gives q = .0233, .0233, .0233, .2375, .3500."""
    p = np.asarray(p, dtype=float)
    if not ((p >= 0) & (p <= 1)).all():         # also false for NaN
        raise MetricInputError("p-values must lie in [0, 1]; leave out funds that were not tested")
    order = np.argsort(p, kind="stable")
    scaled = p[order] * len(p) / np.arange(1, len(p) + 1)
    q = np.empty(len(p))
    q[order] = np.minimum(np.minimum.accumulate(scaled[::-1])[::-1], 1.0)
    return q


def add_q_values(d: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    """Add q_bh, significant_5pct_bh and family_size within each group. Rows without a p-value were not tested: they
    are outside the family and keep empty results."""
    d = d.copy()
    d["q_bh"] = np.nan
    d["significant_5pct_bh"] = pd.array([pd.NA] * len(d), dtype="boolean")
    d["family_size"] = 0
    for _, g in d.groupby(by):
        tested = g.index[g.p_nw.notna()]
        d.loc[g.index, "family_size"] = len(tested)
        d.loc[tested, "q_bh"] = benjamini_hochberg(d.loc[tested, "p_nw"])
        d.loc[tested, "significant_5pct_bh"] = d.loc[tested, "q_bh"] <= ALPHA
    return d


# ---- funds -----------------------------------------------------------------------------------
def inference(con, end=config.WINDOW_END) -> pd.DataFrame:
    """One row per eligible active fund, plan and window, sorted by those keys."""
    funds = [f for (f,) in con.execute("SELECT fund_id FROM staging.universe WHERE role = 'active' AND eligible "
                                       "ORDER BY fund_id").fetchall()]
    d = con.execute("SELECT fund_id, plan, date, excess_ret FROM marts.fund_daily ORDER BY fund_id, plan, date").df()
    d["date"] = pd.to_datetime(d.date)
    series = dict(list(d.groupby(["fund_id", "plan"])))
    end = pd.Timestamp(end)
    rows = []
    for f in funds:
        for plan in PLANS:
            g = series.get((f, plan), d.iloc[:0])
            for window, months in WINDOWS.items():
                start = end - pd.DateOffset(months=months)
                x = g.excess_ret[(g.date > start) & (g.date <= end)]
                r = dict(fund_id=f, plan=plan, window=window, n_obs=len(x),
                         family=f"eligible active funds, {plan} plan, {window}, vs Nifty 100 TRI")
                if len(x) >= MIN_OBS[window] and g.date.min() <= start + START_SLACK:
                    t, p = newey_west_t(x)
                    mean = math.fsum(x) / len(x)
                    r.update(mean_daily_excess=mean, excess_ann_arith=mean * TRADING_DAYS,
                             nw_lags=newey_west_lags(len(x)), t_nw=t, p_nw=p)
                rows.append(r)
    out = pd.DataFrame(rows).reindex(columns=COLS)
    out["nw_lags"] = out.nw_lags.astype("Int64")
    out = add_q_values(out, ["plan", "window"])
    return out.sort_values(["fund_id", "plan", "window"]).reset_index(drop=True)[COLS]


def summary(r: pd.DataFrame) -> str:
    """Counts per plan and window, then every fund that would pass without the correction."""
    lines = [f"{'plan':<8}{'window':<8}{'tested':>7}{'positive':>10}{'p < 0.05':>10}{'q <= 0.05':>11}{'lowest q':>10}"
             f"{'excess needed for p < 0.05':>28}"]
    tested = r[r.p_nw.notna()]
    for (plan, window), g in tested.groupby(["plan", "window"]):
        needed = (g.excess_ann_arith / g.t_nw).median() * Z_ALPHA * 100
        positive, before, after = (g.excess_ann_arith > 0).sum(), (g.p_nw < ALPHA).sum(), g.significant_5pct_bh.sum()
        lines.append(f"{plan:<8}{window:<8}{len(g):>7}{positive:>10}{before:>10}{after:>11}{g.q_bh.min():>10.3f}"
                     f"{f'{needed:.1f} pp a year (median)':>28}")
    for x in tested[tested.p_nw < ALPHA].sort_values(["plan", "window", "p_nw"]).itertuples():
        lines.append(f"  p < 0.05 before the correction: {x.fund_id}, {x.plan} {x.window}: "
                     f"{x.excess_ann_arith * 100:+.2f}% a year, t {x.t_nw:+.2f}, p {x.p_nw:.3f}, q {x.q_bh:.2f}")
    for x in r[r.p_nw.isna()].itertuples():
        lines.append(f"  not tested, window not covered: {x.fund_id}, {x.plan} {x.window}: {x.n_obs} returns")
    return "\n".join(lines)


def run(db: Path = DB, out: Path = OUT) -> dict[str, pd.DataFrame]:
    con = duckdb.connect(str(db), read_only=True)
    try:
        r = inference(con)
    finally:
        con.close()
    out.mkdir(parents=True, exist_ok=True)
    r.to_csv(out / "inference.csv", index=False)
    print(f"inference -> {out / 'inference.csv'}: {r.fund_id.nunique()} eligible active funds, daily excess return vs "
          f"Nifty 100 TRI to {config.WINDOW_END}")
    print(summary(r))
    return dict(inference=r)
