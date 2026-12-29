"""Coverage on the real AMC files (unedited copies, D-008). Every expected value was read from the source sheet itself.
tests/fixtures/coverage/*.json are verbatim dumps of single sheets whose layout no workbook fixture covers."""
import importlib
import json
from pathlib import Path

import pandas as pd
import pytest

from src import config
from src.coverage import benchmarks as B
from src.coverage import compute, ingest
from src.coverage import universe as U
from src.ingest.portfolio_common import PortfolioFormatError, map_header
from src.metrics import core

FX = Path(__file__).parent / "fixtures"
UNI = pd.read_csv(U.UNIVERSE_CSV, keep_default_na=False)
INDEX_FUNDS = pd.read_csv(B.SELECTION_CSV).assign(in_universe=True, v1_fund_id="")
INDEX_FUNDS["fund_key"] = INDEX_FUNDS.scheme_name.map(U.fund_key)
TARGETS = pd.concat([UNI, INDEX_FUNDS], ignore_index=True)
WIDE = {"dsp": 9, "franklin_templeton": 10, "motilal_oswal": 9, "nippon_india": 9, "sundaram": 10, "tata": 10, "uti": 10}


@pytest.fixture(scope="module")
def data():
    """Every workbook fixture, read once. The SBI all-schemes workbook sits in its own folder, so it is parsed by name."""
    d = ingest.run(TARGETS, U.load_aliases(), raw=FX / "portfolios")
    cfg = importlib.import_module("src.ingest.parsers.sbi").CONFIG
    m, r, c = ingest.parse_workbook(next((FX / "portfolios" / "sbi_xlsx").iterdir()), cfg,
                                    U.title_index(TARGETS, "sbi"), ingest.isin_fixes(), {})
    d.rows = pd.concat([d.rows, pd.DataFrame(r)[ingest.ROW_COLS]], ignore_index=True)
    d.meta = pd.concat([d.meta, pd.DataFrame(m)[ingest.META_COLS]], ignore_index=True)
    d.contents += c
    return d


def _sheet(name):
    return json.loads((FX / "coverage" / f"{name}.json").read_text(encoding="utf-8"))["rows"]


def _parse(grid, slug, title):
    cfg = importlib.import_module(f"src.ingest.parsers.{slug}").CONFIG
    meta, rows = ingest.parse_portfolio(grid, cfg, title, ingest.isin_fixes(), lambda m: False)
    return meta, pd.DataFrame(rows)


def _one(d, key, month):
    m = d.meta[(d.meta.fund_key == key) & (d.meta.month == month)]
    assert len(m) == 1 and m.status.iloc[0] == "ok", m.reason.tolist()
    return m.iloc[0], d.rows[(d.rows.fund_key == key) & (d.rows.month == month)]


# ---------------------------------------------------------------- completeness
def test_every_scheme_of_an_amc_is_found_once_in_its_workbook(data):
    act = data.meta[data.meta.fund_key.isin(UNI.fund_key)]
    assert not act.duplicated(["fund_key", "month"]).any()
    assert (act.status == "ok").all(), act.loc[act.status != "ok", ["fund_key", "month", "reason"]].values.tolist()
    for slug, n in WIDE.items():
        have = UNI[(UNI.amc_slug == slug) & UNI.in_universe]
        assert len(have) == n
        for month, g in act[act.amc_slug == slug].groupby("month"):
            missing = set(have.fund_key) - set(g.fund_key)
            assert missing <= {"motilal_oswal_contra_fund"}, (slug, month, missing)      # launched after these two files
    assert set(act[act.source_file.str.contains("30th-September-2025")].fund_key) == set(UNI[UNI.amc_slug == "sbi"].fund_key)
    assert act.recon_gap_lakh.abs().max() <= 1.0


def test_a_scheme_named_on_the_contents_sheet_is_set_aside_not_excluded(data):
    seen = {c.split("[")[0].split("/")[0] for c in data.contents}
    assert seen == {"motilal_oswal", "nippon_india", "sbi", "sundaram"}
    assert all("[index]" in c.lower() for c in data.contents)
    assert not data.meta.reason.fillna("").str.contains("contents sheet").any()


@pytest.mark.skipif(not (config.RAW_AMFI / "NAVAll_2026-09-24.txt").exists(), reason="needs AMFI's full scheme list in data/raw")
def test_each_title_key_names_one_scheme_in_amfis_full_list():
    u, nav = U.build_universe(nav := U.parse_amfi_text(U.navall_snapshot().read_text(encoding="utf-8"), "navall"),
                              pd.read_csv(config.REFERENCE / "scheme_map.csv")), nav
    U.check_title_keys(u, nav)
    assert (u.in_universe.sum(), len(u)) == (328, 331)
    pd.testing.assert_frame_equal(u, UNI.astype(u.dtypes.to_dict()))         # the committed file is the generated one


# ---------------------------------------------------------------- V1 parity without data/raw
@pytest.mark.parametrize("v1_id,key", [
    ("bandhan_lc", "bandhan_large_cap_fund"), ("hdfc_lc", "hdfc_large_cap_fund"), ("sbi_lc", "sbi_large_cap_fund"),
    ("mirae_asset_lc", "mirae_asset_large_cap_fund"), ("nippon_india_lc", "nippon_india_large_cap_fund")])
def test_v1_large_cap_funds_get_v1s_published_number(data, v1_id, key):
    # V1's committed Aug-2026 values; SBI and Mirae hold stock futures, so the futures rules are inside the comparison
    v1 = pd.read_csv(FX / "report" / "metrics" / "fund_summary.csv").set_index("fund_id")
    bench = B.portfolio_weights(data.rows)["bandhan_nifty_100_index_fund", "2026-08"]
    meta = data.meta[(data.meta.fund_key == key) & (data.meta.month == "2026-08")].assign(v1_fund_id=v1_id, benchmark_id="b")
    fm, _ = compute.fund_months(data.rows, meta, {"b": {"2026-08": bench}}, {})
    assert fm.active_share_main.iloc[0] == pytest.approx(v1.at[v1_id, "active_share_main_latest"], abs=1e-9)


# ---------------------------------------------------------------- blocks the shared walker cannot place
def test_franklin_dividend_yield_counts_reits_and_foreign_shares_but_not_the_foreign_etf(data):
    # sub totals on rows 46, 53, 62: shares 186,381.95, REITs 24,431.45, foreign shares 18,154.60; Net Assets 240,915.63.
    # Row 65, a Taiwan ETF (0.96%), is units of another fund
    m, r = _one(data, "franklin_india_dividend_yield_fund", "2026-02")
    eq = r[r.section == "equity"]
    assert len(eq) == 39 + 4 + 6 and "TW0000056001" not in set(eq["isin"])
    assert m.equity_weight_raw == pytest.approx((186381.954225 + 24431.448096 + 18154.60236) / 240915.6299378, abs=1e-9)
    assert {"INE041025011", "INE0FDU25010", "INE1JAR25012", "INE0NDH25011", "US9047678035"} <= set(eq["isin"])


def test_uti_units_listed_under_others_and_a_placeholder_isin(data):
    # rows 3077 and 3089-3092: equity 368,443.69 + trust units 19,541.29; NAV 390,403.66. SKF India (Industrial) is printed
    # as DUM640A01023, which ten other funds hold as INE2J8701016
    m, r = _one(data, "uti_dividend_yield_fund", "2025-10")
    assert m.equity_weight_raw == pytest.approx((368443.69 + 3078.6 + 10069.95 + 3395.9 + 2996.84) / 390403.66, abs=1e-9)
    assert r.set_index("sec_key").at["INE2J8701016", "market_value_lakh"] == pytest.approx(3927.18)


def test_tata_invit_left_out_of_the_printed_equity_total_is_proven_by_the_portfolio_total(data):
    # row 82 prints 1,043,522.78 without the 972.33 of row 81; row 85 PORTFOLIO TOTAL 1,080,129.85 includes it
    m, r = _one(data, "tata_small_cap_fund", "2026-04")
    assert m.equity_weight_raw * m.nav_lakh == pytest.approx(1043522.78 + 972.33, abs=0.01)
    assert abs(m.recon_gap_lakh) < 0.01 and "INE0GGX23010" in set(r.loc[r.section == "equity", "isin"])


def test_sbi_debenture_is_not_a_holding_and_futures_go_to_the_share(data):
    m, r = _one(data, "sbi_focused_fund", "2025-09")                         # row 28 the share, row 46 the debenture (0.89%)
    assert {"INE775A01035", "INE775A08105"} <= set(r["isin"].dropna())
    assert m.equity_weight_raw == pytest.approx((3264778.56 + 449474.61 + 34485) / 3891682.22, abs=1e-9)
    assert not B.is_ordinary("INE775A08105")
    shares = compute.Shares(data.rows)
    assert shares.underlying("2025-09", "Samvardhana Motherson International Ltd. 28-OCT-25", None, 105.65) == "INE775A01035"


def test_absl_foreign_block_has_its_own_total_and_a_missing_row_is_caught():
    grid = _sheet("absl_dividend_yield_2025-09")                             # rows 61 and 68: 134,211.85 and 6,303.70
    m, r = _parse(grid, "aditya_birla_sun_life", "ADITYA BIRLA SUN LIFE DIVIDEND YIELD FUND")
    assert m["equity_weight_raw"] == pytest.approx((134211.85 + 6303.7) / 144522.33, abs=1e-9) and abs(m["recon_gap_lakh"]) < 0.01
    lvmh = next(i for i, row in enumerate(grid) if "FR0000121014" in row)
    with pytest.raises(PortfolioFormatError, match="do not reconcile"):
        _parse(grid[:lvmh] + grid[lvmh + 1:], "aditya_birla_sun_life", "ADITYA BIRLA SUN LIFE DIVIDEND YIELD FUND")


def test_dsp_value_arbitrage_futures_foreign_shares_and_two_lots():
    # rows 48, 58, 80: shares 143,744.50, arbitrage shares 10,233.03, foreign shares 19,176.50; NAV 214,307.94
    m, r = _parse(_sheet("dsp_value_2026-07"), "dsp", "DSP Value Fund")
    assert m["equity_weight_raw"] == pytest.approx((143744.5 + 10233.03 + 19176.5) / 214307.94, abs=1e-9)
    fut = r[r.section == "derivative"].set_index("instrument_name")
    assert dict(fut.derivative_kind) == {
        "NIFTY Aug26": "index_future", "Bajaj Finance Ltd Aug26": "stock_future",
        "Kotak Mahindra Bank Ltd Aug26": "stock_future", "Reliance Industries Ltd Aug26": "stock_future"}
    assert not r.loc[r.section == "equity", "isin"].isin(["IE00BYZ0B213", "US4642873255"]).any()       # overseas funds
    main, eq, loose, problem = compute.fund_weights(r.itertuples(), "2026-07", "", compute.Shares(r.assign(month="2026-07")),
                                                    {("ref_nifty50_motilal", "2026-07"): {"INE090A01021": 1.0}})
    assert problem == "" and loose == 0                                      # Kotak: two lots of shares less the short future
    assert eq["INE237A01036"] == pytest.approx((1855.27 + 3629.79) / 214307.94)
    assert main["INE237A01036"] == pytest.approx((1855.27 + 3629.79 - 3638.16) / 214307.94)
    assert main["INE090A01021"] == pytest.approx((17370.74 + 9536.514) / 214307.94)


def test_a_futures_note_that_repeats_listed_positions_is_accepted_only_if_the_prices_agree():
    grid, title = _sheet("sundaram_multi_cap_2026-08"), "Sundaram Multi Cap Fund"        # rows 103-105 and 211-213
    m, r = _parse(grid, "sundaram", title)
    fut = r[r.section == "derivative"].set_index("name_key").market_value_lakh
    assert sorted(fut) == pytest.approx([401.1975, 813.4833, 1254.645])
    row = next(i for i, x in enumerate(grid) if "KEI Industries Ltd SEP-2026" in x and "Long" in x)
    other = [*grid[:row], [5000.0 if v == 5533.9 else v for v in grid[row]], *grid[row + 1:]]
    with pytest.raises(PortfolioFormatError, match="unmapped derivatives"):  # a position the main table does not have
        _parse(other, "sundaram", title)


# ---------------------------------------------------------------- benchmarks
def test_index_portfolios_are_whole_and_hold_no_trust_units(data):
    w = B.portfolio_weights(data.rows[data.rows.fund_key.isin(INDEX_FUNDS.fund_key)])
    n = {"nifty500": 500, "nifty_midcap150": 150, "nifty_smallcap250": 250, "nifty100": 100}
    ids = INDEX_FUNDS.set_index("fund_key").index_id
    assert {ids[f] for f, _ in w} == set(n)
    for (f, month), x in w.items():
        assert n[ids[f]] - 1 <= len(x) <= n[ids[f]] + 4, (f, month, len(x))
        assert sum(x.values()) == pytest.approx(1, abs=1e-9)
        assert all(k.startswith("INE") and k[7:9] in ("01", "04") for k in x), (f, month)


def test_multicap_composite_from_real_portfolios_puts_half_in_the_nifty_100(data):
    w = B.portfolio_weights(data.rows)
    key = {"nifty100": "Motilal Oswal Nifty 100 ETF", "nifty_midcap150": "Motilal Oswal Nifty Midcap 150 Index Fund",
           "nifty_smallcap250": "Motilal Oswal Nifty Smallcap 250 Index Fund"}
    parts = {i: w[U.fund_key(f), "2026-04"] for i, f in key.items()}
    mix = B.blend(parts, B.COMPOSITES["nifty500_multicap_50_25_25"])
    assert sum(v for k, v in mix.items() if k in parts["nifty100"]) == pytest.approx(0.50, abs=0.001)
    assert sum(v for k, v in mix.items() if k in parts["nifty_smallcap250"]) == pytest.approx(0.25, abs=0.001)
    whole = w["motilal_oswal_nifty_500_index_fund", "2026-04"]               # 100 + 150 + 250 names are the Nifty 500
    assert len(set(mix) ^ set(whole)) <= 8 and core.active_share(mix, whole) > 0.10


def test_selective_reader_returns_the_same_cells_as_read_grid():
    f = next((FX / "portfolios" / "dsp").iterdir())
    cfg = importlib.import_module("src.ingest.parsers.dsp").CONFIG
    got = ingest.matching_sheets(f, cfg, U.title_index(TARGETS, "dsp"))
    full = ingest.read_grid(f)
    assert len(got) >= 9 and all(any(map_header(r) for r in g) and g == full[s] for s, (_, _, g) in got.items())
