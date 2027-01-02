"""Inference step: the statistics against examples worked by hand, the table against real NAVs recomputed from scratch.

tests/fixtures/inference/<code>.json are verbatim excerpts of the mfapi.in files (D-008): UTI Large Cap (100651),
quant Large Cap (150441, first NAV 12-Aug-2022) and Axis Nifty 100 Index Fund (147665), regular plans, 25-Aug-2021 to
04-Sep-2026. The TRI is licensed and is not in the repository, so the index fund's NAV stands in for it here."""
import csv
import json
import math
import statistics
from datetime import date, datetime
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from src import config
from src.analysis import inference as inf
from src.ingest.benchmark import aligned_daily_returns
from src.ingest.nav import parse_mfapi
from src.metrics import compute
from src.metrics.core import MetricInputError

FX = Path(__file__).parent / "fixtures" / "inference"
UTI, QUANT, INDEX = 100651, 150441, 147665
END = date(2026, 8, 31)


def nav(code):
    return parse_mfapi(json.loads((FX / f"{code}.json").read_text(encoding="utf-8")), code)[1]


@pytest.fixture(scope="module")
def con():
    """The two tables the step reads, filled with real fund returns. 'ghost_lc' is eligible but has no returns at all."""
    bench = nav(INDEX).rename(columns={"nav_date": "date", "nav": "tri"})
    frames = []
    for fund, code in (("uti_lc", UTI), ("quant_lc", QUANT)):
        r = aligned_daily_returns(bench, nav(code)).rename_axis("date").reset_index()
        frames.append(r.assign(fund_id=fund, role="active", plan="regular", n_tri_days=1, excess_ret=r.fund_ret - r.bench_ret))
    daily = pd.concat(frames)  # noqa: F841  read by DuckDB
    universe = pd.DataFrame({"fund_id": ["uti_lc", "quant_lc", "ghost_lc", "young_lc", "index_fund"],  # noqa: F841
                             "role": ["active"] * 4 + ["index"], "eligible": [True, True, True, False, True]})
    c = duckdb.connect()
    c.execute("CREATE SCHEMA marts; CREATE SCHEMA staging")
    c.execute("CREATE TABLE marts.fund_daily AS SELECT * FROM daily")
    c.execute("CREATE TABLE staging.universe AS SELECT * FROM universe")
    yield c
    c.close()


# ---------- Newey-West

def test_newey_west_hand_example():
    # x = (3, 1, 2, -2): mean 1, e = (2, 0, 1, -3), g0 = 3.5, g1 = -0.75, g2 = (1*2 + (-3)*0) / 4 = 0.5
    x = [3, 1, 2, -2]
    assert inf.newey_west_t(x, 1)[0] == pytest.approx(1 / math.sqrt(2.75 / 4), abs=1e-15)
    # two lags, weights 2/3 and 1/3: V = 3.5 + 2 * (2/3) * (-0.75) + 2 * (1/3) * 0.5 = 2.8333
    assert inf.newey_west_t(x, 2)[0] == pytest.approx(1 / math.sqrt((3.5 - 1 + 1 / 3) / 4), abs=1e-15)


def test_no_lags_is_the_plain_t_statistic_with_divisor_n(con):
    x = con.execute("SELECT excess_ret FROM marts.fund_daily WHERE fund_id = 'uti_lc' ORDER BY date").df().excess_ret.tolist()
    n = len(x)
    plain = statistics.fmean(x) / (statistics.stdev(x) / math.sqrt(n))             # divisor n - 1
    assert inf.newey_west_t(x, 0)[0] == pytest.approx(plain * math.sqrt(n / (n - 1)), rel=1e-12)


def test_lag_rule():
    # 4 * 2.45^(2/9) = 4.88 ; 4 * 4.91^(2/9) = 5.70 ; 4 * 12.28^(2/9) = 6.98
    assert [inf.newey_west_lags(n) for n in (100, 245, 491, 1228)] == [4, 4, 5, 6]


def test_p_value_is_two_sided_normal():
    t, p = inf.newey_west_t([3, 1, 2, -2], 1)
    assert p == pytest.approx(2 * (1 - statistics.NormalDist().cdf(t)), abs=1e-15)
    assert inf.newey_west_t([-3, -1, -2, 2], 1) == pytest.approx((-t, p), abs=1e-15)   # sign flips, p does not
    assert math.erfc(inf.Z_ALPHA / math.sqrt(2)) == pytest.approx(inf.ALPHA, abs=1e-15)


@pytest.mark.parametrize("x, lags", [([1.0], 0), ([1.0, float("nan"), 2.0], 0), ([0.1, 0.1, 0.1], 0), ([1.0, 2.0], 2)])
def test_newey_west_refuses_unusable_input(x, lags):
    with pytest.raises(MetricInputError):
        inf.newey_west_t(x, lags)


# ---------- Benjamini-Hochberg

def test_bh_hand_example():
    # sorted p * 5 / rank = .0500, .0325, .0233, .2375, .3500 ; minimum from the right ; back in the order given
    q = inf.benjamini_hochberg([.350, .013, .010, .190, .014])
    assert q == pytest.approx([.350, .07 / 3, .07 / 3, .2375, .07 / 3], abs=1e-15)


def test_bh_published_example():
    # Benjamini and Hochberg (1995), section 3.2: 15 p-values, the first four are rejected at 5%.
    # p(4) = .0095 <= 4/15 * .05 = .0133, and no larger p-value meets its own bound (p(5) = .0201 > .0167).
    p = [.0001, .0004, .0019, .0095, .0201, .0278, .0298, .0344, .0459, .3240, .4262, .5719, .6528, .7590, 1.000]
    q = inf.benjamini_hochberg(p)
    assert (q <= 0.05).tolist() == [True] * 4 + [False] * 11
    assert q[3] == pytest.approx(.0095 * 15 / 4) and q[-1] == 1.0


def test_q_values_are_monotonic_and_ignore_input_order():
    p = np.array([.04, .001, .04, .9, .03, .2, .0005, 1.0, .51])
    q = inf.benjamini_hochberg(p)
    assert (np.diff(q[np.argsort(p)]) >= 0).all() and (q >= p).all() and (q <= 1).all()
    assert q[0] == q[2]                                                            # equal p-values, equal q-values
    shuffled = [5, 3, 8, 0, 7, 1, 6, 2, 4]
    assert inf.benjamini_hochberg(p[shuffled]) == pytest.approx(q[shuffled], abs=0)


def test_bh_refuses_untested_funds():
    with pytest.raises(MetricInputError, match="not tested"):
        inf.benjamini_hochberg([0.01, float("nan")])


# ---------- the table

def test_every_eligible_fund_has_a_row_for_each_plan_and_window(con):
    r = inf.inference(con, END)
    assert list(r.columns) == inf.COLS
    assert set(r.fund_id) == {"uti_lc", "quant_lc", "ghost_lc"}                    # not the index fund, not the ineligible one
    assert len(r) == 3 * 2 * 2 and not r.duplicated(["fund_id", "plan", "window"]).any()
    assert r.equals(r.sort_values(["fund_id", "plan", "window"]).reset_index(drop=True))


def test_short_history_is_reported_not_dropped(con):
    # quant's first return is 16-Aug-2022: 24 months to 31-Jul-2024 start on 31-Jul-2022, more than a week before it
    r = inf.inference(con, date(2024, 7, 31)).set_index(["fund_id", "plan", "window"])
    short, full = r.loc[("quant_lc", "regular", "24m")], r.loc[("quant_lc", "regular", "12m")]
    assert short.n_obs > 400 and pd.isna(short.t_nw) and pd.isna(short.q_bh) and pd.isna(short.significant_5pct_bh)
    assert full.n_obs > 200 and pd.notna(full.q_bh)
    assert short.family_size == 1 and full.family_size == 2                        # an untested fund is outside the family
    ghost = r.loc[("ghost_lc", "regular", "12m")]
    assert ghost.n_obs == 0 and pd.isna(ghost.p_nw)


def test_window_rule_is_the_one_v1_uses(con, monkeypatch):
    monkeypatch.setattr(config, "WINDOW_START", date(2024, 1, 1))
    monkeypatch.setattr(config, "WINDOW_END", date(2024, 7, 31))
    v1 = compute.returns_rolling(con)
    for end, g in v1.groupby("month_end"):
        ours = inf.inference(con, end).set_index(["fund_id", "plan", "window"])
        for x in g.itertuples():
            row = ours.loc[(x.fund_id, x.plan, x.window)]
            assert row.n_obs == x.n_obs and pd.notna(row.t_nw) == (x.status == "ok"), (x.fund_id, end, x.window)
    assert set(v1.status) == {"ok", "insufficient_history"}                        # both branches were compared


def test_uti_recomputed_from_raw_navs(con):
    """Same numbers from the raw JSON with plain Python: no pandas, no numpy, no project code."""
    def raw(code):
        rows = json.loads((FX / f"{code}.json").read_text(encoding="utf-8"))["data"]
        return {datetime.strptime(x["date"], "%d-%m-%Y").date(): float(x["nav"]) for x in rows}
    fund, bench = raw(UTI), raw(INDEX)
    days = sorted(set(fund) & set(bench))
    ex = [fund[b] / fund[a] - bench[b] / bench[a] for a, b in zip(days, days[1:]) if date(2024, 8, 31) < b <= END]
    n, mean = len(ex), sum(ex) / len(ex)
    dev = [v - mean for v in ex]
    lags = int(4 * (n / 100) ** (2 / 9))
    var = sum(v * v for v in dev) / n
    for j in range(1, lags + 1):
        var += 2 * (1 - j / (lags + 1)) * sum(dev[i] * dev[i - j] for i in range(j, n)) / n
    r = inf.inference(con, END).set_index(["fund_id", "plan", "window"]).loc[("uti_lc", "regular", "24m")]
    assert r.n_obs == n and r.nw_lags == lags == 5
    assert r.mean_daily_excess == pytest.approx(mean, rel=1e-10) and r.excess_ann_arith == pytest.approx(mean * 252, rel=1e-10)
    assert r.t_nw == pytest.approx(mean / math.sqrt(var / n), rel=1e-10)


def test_run_writes_the_table_and_a_summary(con, tmp_path, capsys):
    db = tmp_path / "wh.duckdb"
    con.execute(f"ATTACH '{db}' AS f; CREATE SCHEMA f.marts; CREATE SCHEMA f.staging")
    con.execute("CREATE TABLE f.marts.fund_daily AS SELECT * FROM memory.marts.fund_daily")
    con.execute("CREATE TABLE f.staging.universe AS SELECT * FROM memory.staging.universe; DETACH f")
    first = inf.run(db, tmp_path / "a")["inference"]
    text = capsys.readouterr().out
    assert "q <= 0.05" in text and "not tested, window not covered: ghost_lc" in text
    inf.run(db, tmp_path / "b")
    a, b = ((tmp_path / d / "inference.csv").read_bytes() for d in "ab")
    assert a == b                                                                  # same input, same bytes
    with open(tmp_path / "a" / "inference.csv", encoding="utf-8", newline="") as f:
        back = [float(row["t_nw"]) for row in csv.DictReader(f) if row["t_nw"]]
    assert back == first.t_nw.dropna().tolist()                                    # full precision survives the file
