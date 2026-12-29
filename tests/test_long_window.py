"""Five-year step: calendar and window rules on small examples worked by hand, one real fund recomputed from raw NAVs.

Fixtures: tests/fixtures/inference/ (verbatim excerpts, D-008; see tests/test_inference.py). scheme_map.csv,
scheme_events.csv and ter_api_scheme_names.csv there hold the rows of these schemes only, unedited."""
import json
import math
import shutil
import statistics
from datetime import date, datetime
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from src.analysis import long_window as lw
from src.analysis.long_window import LongWindowError

FX = Path(__file__).parent / "fixtures" / "inference"
END = date(2026, 8, 31)
LABEL = "Axis Nifty 100 Index Fund"
# Days since the TRI starts (01-Sep-2023) on which the index fund published a NAV and the exchange was shut:
# year-ends and weekend month-ends (data/quality/calendar_mismatch.csv, D-014).
CLOSED = pd.to_datetime(["2024-03-31", "2024-08-31", "2024-11-30", "2025-03-31", "2025-05-31", "2025-08-31", "2025-11-30",
                         "2026-01-31", "2026-02-28", "2026-03-31", "2026-05-31"])


@pytest.fixture(scope="module")
def navs():
    return lw.load(pd.read_csv(FX / "scheme_map.csv"), FX, plans=("regular",))


@pytest.fixture(scope="module")
def tri_days(navs):
    """The exchange's calendar rebuilt from public NAV dates: the TRI file itself is licensed."""
    d = navs[(lw.COMPARATOR, "regular")].index
    return d[(d >= "2023-09-01") & ~d.isin(CLOSED)]


@pytest.fixture(scope="module")
def table(navs, tri_days):
    return lw.long_window(navs, LABEL, tri_days, END).set_index("fund_id")


def series(values):
    return pd.Series(list(values.values()), index=pd.to_datetime(list(values)))


# ---------- calendar

def test_returns_use_days_both_funds_have_and_the_exchange_traded():
    # the calendar on file starts on Wed 5 Aug. Fri 31 Jul to Mon 3 Aug lie before it: weekdays stay, Saturday goes.
    # Tue 4 Aug: no fund NAV. Thu 6 Aug: no fund NAV. Sun 9 Aug: both have a NAV but the exchange was shut.
    tri = pd.to_datetime(["2026-08-05", "2026-08-06", "2026-08-07", "2026-08-10"])
    fund = series({"2026-07-31": 10.0, "2026-08-01": 10.0, "2026-08-03": 10.1, "2026-08-05": 10.2, "2026-08-07": 10.4,
                   "2026-08-09": 10.4, "2026-08-10": 10.5})
    index = series({"2026-07-31": 20.0, "2026-08-01": 20.0, "2026-08-03": 20.2, "2026-08-04": 20.3, "2026-08-05": 20.4,
                    "2026-08-06": 20.5, "2026-08-07": 20.6, "2026-08-09": 20.6, "2026-08-10": 20.9})
    r = lw.common_returns(fund, index, tri)
    assert [(a.date().day, b.date().day) for a, b in zip(r.prev_date, r.index)] == [(31, 3), (3, 5), (5, 7), (7, 10)]
    friday = r.loc["2026-08-07"]                                        # spans Thursday in BOTH funds, nothing filled in
    assert friday.fund == pytest.approx(10.4 / 10.2 - 1, abs=1e-15)
    assert friday.comparator == pytest.approx(20.6 / 20.4 - 1, abs=1e-15)


# ---------- one real fund, recomputed

def test_uti_five_years_recomputed_from_raw_navs(table):
    """Same row from the raw JSON with plain Python: no pandas, no numpy, no project code."""
    def raw(code):
        rows = json.loads((FX / f"{code}.json").read_text(encoding="utf-8"))["data"]
        return {datetime.strptime(x["date"], "%d-%m-%Y").date(): float(x["nav"]) for x in rows}
    uti, index = raw(100651), raw(147665)
    closed = {d.date() for d in CLOSED}
    days = [d for d in sorted(set(uti) & set(index)) if date(2021, 8, 31) <= d <= END and d not in closed]
    pairs = list(zip(days, days[1:]))
    ex = [(uti[b] / uti[a] - 1) - (index[b] / index[a] - 1) for a, b in pairs]
    n, mean = len(ex), math.fsum(ex) / len(ex)
    lags = int(4 * (n / 100) ** (2 / 9))
    var = sum((v - mean) ** 2 for v in ex) / n
    for j in range(1, lags + 1):
        var += 2 * (1 - j / (lags + 1)) * sum((ex[i] - mean) * (ex[i - j] - mean) for i in range(j, n)) / n
    uti_ann, index_ann = ((nav[days[-1]] / nav[days[0]]) ** (1 / 5) - 1 for nav in (uti, index))   # end over start, 5 years
    r = table.loc["uti_lc"]
    assert (r.status, r.start, r.end, r.years, r.n_obs) == ("ok", date(2021, 8, 31), END, 5.0, n)
    assert n == 1228 and lags == 6
    assert r.fund_return_ann == pytest.approx(uti_ann, rel=1e-10)
    assert r.comparator_return_ann == pytest.approx(index_ann, rel=1e-10)
    assert r.excess_ann == pytest.approx(uti_ann - index_ann, rel=1e-9) and r.excess_ann < 0
    assert r.tracking_error == pytest.approx(statistics.stdev(ex) * math.sqrt(252), rel=1e-10)
    assert r.t_nw == pytest.approx(mean / math.sqrt(var / n), rel=1e-10)
    assert r.p_nw == pytest.approx(2 * statistics.NormalDist().cdf(-abs(r.t_nw)), rel=1e-9)


# ---------- windows that are not full

def test_short_history_is_reported_not_dropped(table):
    q = table.loc["quant_lc"]
    assert q.status == "insufficient_history" and q.start == date(2022, 8, 12) and "starts on 2022-08-12" in q.reason
    assert q.years == pytest.approx(4.05, abs=0.01) and q.n_obs == 992   # what is on file, not five years
    assert q[["fund_return_ann", "comparator_return_ann", "excess_ann", "tracking_error", "t_nw", "p_nw", "q_bh"]].isna().all()
    assert pd.isna(q.significant_5pct_bh)
    assert table.loc["uti_lc", "q_bh"] == table.loc["uti_lc", "p_nw"]   # a family of one: quant is not counted in it
    assert pd.isna(table.loc["uti_lc", "reason"])


def test_history_that_stops_or_has_holes_gets_no_result(navs, tri_days):
    uti, index = navs[("uti_lc", "regular")], navs[(lw.COMPARATOR, "regular")]
    stopped = lw.compare(lw.common_returns(uti[uti.index <= "2026-08-20"], index, tri_days), END)
    assert stopped["status"] == "insufficient_history" and "ends on 2026-08-20" in stopped["reason"]
    holes = lw.compare(lw.common_returns(uti.iloc[::2], index, tri_days), END)
    assert holes["status"] == "insufficient_history" and "at least 1000" in holes["reason"]
    nothing = lw.compare(lw.common_returns(uti[uti.index < "2021-08-31"], index, tri_days), END)
    assert nothing["n_obs"] == 0 and "no NAV on file" in nothing["reason"] and "start" not in nothing


def test_comparator_must_cover_the_window(navs, tri_days):
    short = navs | {(lw.COMPARATOR, "regular"): navs[(lw.COMPARATOR, "regular")].loc["2022-02-25":]}
    with pytest.raises(LongWindowError, match="Choose a comparator with a longer history"):
        lw.long_window(short, LABEL, tri_days, END)


# ---------- scheme checks

def test_scheme_checks_real_funds(navs, tri_days):
    c = lw.scheme_checks(navs, pd.read_csv(FX / "ter_api_scheme_names.csv"), tri_days, END).set_index("fund_id")
    assert c.loc["uti_lc", "largest_gap_date"] == date(2024, 6, 4)       # election results day: index fund -6.5%, UTI -4.5%
    assert not c.renamed_in_ter_files.any()                              # quant's two spellings differ only in capitals
    assert c.loc["quant_lc", "names_in_ter_files"] == "QUANT LARGE CAP FUND | quant Large Cap Fund"
    # the excerpt starts on 25-Aug-2021, days before the window, so the rule for young schemes applies to it
    assert "under 12 months before the window starts" in c.loc["uti_lc", "caution"]


def test_scheme_checks_flag_a_jump_and_a_rename_and_stop_on_a_bad_nav(navs, tri_days):
    names = pd.DataFrame({"fund_id": "uti_lc", "scheme_name": ["Old Bluechip Fund", "New Large Cap Fund"],
                          "min": ["2024-09", "2025-06"], "max": ["2025-06", "2026-08"]})
    uti = navs[("uti_lc", "regular")]
    jump = uti.copy(); jump[jump.index >= "2023-01-02"] *= 1.2           # as if two NAV series had been joined
    c = lw.scheme_checks(navs | {("uti_lc", "regular"): jump}, names, tri_days, END).set_index("fund_id").loc["uti_lc"]
    assert "abs_daily_move_gt_10pct on 2023-01-02" in c.caution and c.largest_move_date == date(2023, 1, 2)
    assert c.renamed_in_ter_files
    zero = uti.copy(); zero[pd.Timestamp("2023-01-02")] = 0.0
    with pytest.raises(LongWindowError, match="100651.json"):
        lw.scheme_checks(navs | {("uti_lc", "regular"): zero}, names, tri_days, END)


def test_missing_input_says_which_step_to_run(tmp_path):
    with pytest.raises(LongWindowError, match="run_pipeline.py nav"):
        lw.load(pd.read_csv(FX / "scheme_map.csv"), tmp_path)
    with pytest.raises(LongWindowError, match="warehouse steps first.*wh.duckdb"):
        lw.run(tmp_path / "wh.duckdb", FX, FX, FX, tmp_path)


# ---------- the whole step

@pytest.fixture(scope="module")
def step(tmp_path_factory, navs, tri_days):
    """Inputs for run(). scheme_map.csv is altered in the temp copy only: the direct codes point at the regular-plan files,
    so both plans must give the same numbers. The bench_ret column holds UTI, since the TRI cannot be committed."""
    d = tmp_path_factory.mktemp("lw")
    for f in FX.glob("*"):
        shutil.copy(f, d / f.name)
    m = pd.read_csv(d / "scheme_map.csv")
    m.assign(direct_code=m.regular_code).to_csv(d / "scheme_map.csv", index=False)
    r = lw.common_returns(navs[(lw.COMPARATOR, "regular")], navs[("uti_lc", "regular")], tri_days)
    r = r.rename(columns={"fund": "fund_ret", "comparator": "bench_ret"}).rename_axis("date").reset_index()
    daily = pd.concat([r.assign(fund_id=lw.COMPARATOR, plan=p) for p in ("regular", "direct")])  # noqa: F841  read by DuckDB
    days = pd.DataFrame({"tri_date": tri_days})  # noqa: F841  read by DuckDB
    con = duckdb.connect(str(d / "wh.duckdb"))
    con.execute("CREATE SCHEMA marts; CREATE SCHEMA intermediate")
    con.execute("CREATE TABLE marts.fund_daily AS SELECT * FROM daily")
    con.execute("CREATE TABLE intermediate.tri_calendar AS SELECT * FROM days")
    con.close()
    return d


def test_run_writes_three_tables_and_a_summary(step, tmp_path, capsys, monkeypatch):
    for name in ("long_window", "scheme_checks", "comparator_vs_tri"):   # the fixtures end in Sep-2026 whatever the release is
        f = getattr(lw, name)
        monkeypatch.setattr(lw, name, lambda *a, f=f: f(*a, END))
    a = lw.run(step / "wh.duckdb", step, step, step, tmp_path / "a")
    text = capsys.readouterr().out
    lw.run(step / "wh.duckdb", step, step, step, tmp_path / "b")
    for name in ("long_window", "long_window_comparator", "long_window_checks"):
        assert (tmp_path / "a" / f"{name}.csv").read_bytes() == (tmp_path / "b" / f"{name}.csv").read_bytes()
    t = a["long_window"]
    assert list(t.columns) == lw.COLS and list(zip(t.fund_id, t.plan)) == [(f, p) for f in ("quant_lc", "uti_lc")
                                                                          for p in ("direct", "regular")]
    direct, regular = (t[t.plan == p].drop(columns="plan").reset_index(drop=True) for p in ("direct", "regular"))
    pd.testing.assert_frame_equal(direct, regular)
    assert "no full five years: quant_lc" in text and "not visible:" in text


def test_the_two_yardsticks_add_up(step, navs, tri_days):
    """Over one window, fund minus index fund plus index fund minus TRI is fund minus TRI. UTI stands in for the TRI."""
    con = duckdb.connect(str(step / "wh.duckdb"), read_only=True)
    bridge = lw.comparator_vs_tri(con, LABEL, END).set_index("plan").loc["regular"]
    con.close()
    pair = lambda a, b: lw.compare(lw.common_returns(navs[(a, "regular")], navs[(b, "regular")], tri_days), END, 24, 400)
    quant_vs_index, quant_vs_tri = pair("quant_lc", lw.COMPARATOR), pair("quant_lc", "uti_lc")
    assert bridge.n_obs == quant_vs_tri["n_obs"] == 491
    assert quant_vs_index["excess_ann"] + bridge.comparator_excess_ann == pytest.approx(quant_vs_tri["excess_ann"], abs=1e-12)
