"""P4 integration: the code in src/metrics/compute.py run on the warehouse fixture (tests/fixtures/warehouse, verbatim
subsets of real P2 outputs; see tests/test_warehouse.py)."""
import shutil
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from src.metrics import compute
from src.warehouse.build import build

FIX = Path(__file__).parent / "fixtures" / "warehouse"


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    d = tmp_path_factory.mktemp("m")
    shutil.copytree(FIX, d / "in")
    build(d / "wh.duckdb", d / "in" / "interim", d / "in" / "reference", window=(date(2026, 1, 1), date(2026, 12, 31)))
    c = duckdb.connect(str(d / "wh.duckdb"), read_only=True)
    yield c
    c.close()


def test_active_share_equals_formula_on_the_mart(con):
    a = compute.active_share_monthly(con)
    assert set(zip(a.fund_id, a.month)) == {("kotak_mahindra_lc", "2026-07"), ("icici_prudential_lc", "2026-07"),
                                            ("dsp_lc", "2026-03")}
    w = con.execute("SELECT * FROM marts.fund_month_weights").df()
    assert not w.non_ordinary.any()                          # nothing of that kind in the fixture
    icici = a[a.fund_id == "icici_prudential_lc"].iloc[0]    # its written call on Infosys (no ISIN, -720,000) is left out
    assert icici.n_dropped_keys == 1 and icici.dropped_main == pytest.approx(-1.6e-5, abs=1e-6)
    for r in a[a.fund_id != "icici_prudential_lc"].itertuples():
        g = w[(w.fund_id == r.fund_id) & (pd.to_datetime(w.month).dt.strftime("%Y-%m") == r.month)]
        assert r.active_share_main == pytest.approx(0.5 * (g.w_fund_main - g.w_bench).abs().sum(), abs=1e-12)
        assert r.active_share_equity_only == pytest.approx(0.5 * (g.w_fund_equity_only - g.w_bench).abs().sum(), abs=1e-12)
        assert 0 < r.active_share_main < 1 and r.dropped_main == 0
    k = a.set_index("fund_id").loc["kotak_mahindra_lc"]
    assert k.active_share_main != pytest.approx(k.active_share_equity_only, abs=1e-6)   # futures change the answer


def test_written_calls_and_other_securities_are_left_out_on_both_sides():
    """Fund: HDFC Bank 60, ICICI Bank 41, a written call -1. Index: HDFC Bank 50, ICICI Bank 49, a preference share 1."""
    c = duckdb.connect()
    c.execute("CREATE SCHEMA staging; CREATE SCHEMA marts")
    c.execute("""CREATE TABLE staging.holdings AS SELECT 'f' AS fund_id, DATE '2025-12-01' AS month, 'equity' AS section, * FROM (VALUES
        ('INE040A01034', 'hdfc bank', 'HDFC Bank', 60.0), (NULL, 'infosys', 'Infosys Ltd.', -72.0)) t(isin, name_key, instrument_name, quantity)""")
    c.execute("""CREATE TABLE marts.fund_month_weights AS SELECT 'f' AS fund_id, DATE '2025-12-01' AS month, * FROM (VALUES
        ('INE040A01034', 0.60, 0.60, 0.50, false), ('INE090A01021', 0.41, 0.41, 0.49, false),
        ('NOISIN:infosys', -0.01, -0.01, 0.0, false), ('INE494B04019', 0.0, 0.0, 0.01, true))
        t(sec_key, w_fund_main, w_fund_equity_only, w_bench, non_ordinary)""")
    (_, _, main, eq, bench, d_main, _, d_bench, n), = compute.iter_weights(c)
    assert main == eq == pytest.approx({"INE040A01034": 60 / 101, "INE090A01021": 41 / 101})
    assert bench == pytest.approx({"INE040A01034": 50 / 99, "INE090A01021": 49 / 99})
    assert (d_main, d_bench, n) == (pytest.approx(-0.01), pytest.approx(0.01), 2)


def test_rolling_windows_refuse_partial_history(con):
    rr = compute.returns_rolling(con)
    assert len(rr) > 0 and (rr.status == "insufficient_history").all()   # fixture holds ~8 returns
    assert "tracking_error" not in rr.columns or rr.tracking_error.isna().all()


def test_turnover_needs_consecutive_months(con):
    t = compute.turnover_monthly(con)
    assert t.empty                                          # fixture months (Mar, Jul) are not consecutive


def test_a_plan_amfi_leaves_blank_is_read_from_the_asset_file():
    """Rows as published: AMFI's scheme list of 24-Sep-2026 has no plan for these codes, its Jan-Mar 2026 asset file names
    the plan. Edelweiss Plan B is neither regular nor direct, so it is counted and left out, not guessed."""
    rows = pd.DataFrame([
        (152352, "", "Motilal Oswal Large Cap Regular Plan Growth"), (152353, "", "Motilal Oswal Large Cap Regular Plan IDCW"),
        (152354, "", "Motilal Oswal Large Cap Direct Plan Growth"), (119527, None, "Aditya Birla Sun Life Large Cap Fund-DIRECT - IDCW"),
        (111935, "", "Edelweiss Large Cap Fund -Plan B - Growth option"), (138309, "", None),
        (100218, "Regular Plan", "JM Large Cap Fund (Regular) - IDCW"), (120123, "Direct Plan", None)],
        columns=["scheme_code", "plan", "asset_name"])
    assert compute.plan_of(rows).tolist() == ["regular", "regular", "direct", "direct", "", "", "regular", "direct"]
