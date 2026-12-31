"""Coverage rules on small hand-worked inputs (D-008: these test logic and never feed an analysis). Names, titles and ISINs
are real; the weights are chosen so each answer can be checked on paper."""
from datetime import date

import pandas as pd
import pytest

from src.coverage import benchmarks as B
from src.coverage import compute, ingest, run
from src.coverage import universe as U
from src.ingest.portfolio_common import ParserConfig, PortfolioFormatError

CFG = ParserConfig(amc_slug="t", pct_unit="fraction")
HDFCB, ICICIB, INFY = "INE040A01034", "INE090A01021", "INE009A01021"
AIRTEL, AIRTEL_PP = "INE397D01024", "IN9397D01014"               # fully paid, partly paid
MOTHERSON, MOTHERSON_DEB = "INE775A01035", "INE775A08105"        # share, debenture
EMBASSY, TVS_PREF = "INE041025011", "INE494B04019"               # REIT unit, preference share


# ---------------------------------------------------------------- universe and title matching
@pytest.mark.parametrize("sheet,amfi", [       # title printed in the workbook, name in AMFI's file
    ("DSP Mid Cap Fund", "DSP Midcap Fund"), ("DSP Multicap Fund", "DSP Multi Cap Fund"),
    ("SBI Smallcap Fund", "SBI SMALL CAP FUND"), ("SBI Large and Midcap Fund", "SBI LARGE & MIDCAP FUND"),
    ("Sundaram Flexi Cap Fund", "Sundaram Flexicap Fund"), ("Motilal Oswal Flexicap Fund", "Motilal Oswal Flexi Cap Fund"),
    ("Sundaram Large and Mid Cap Fund", "Sundaram Large and Midcap Fund"),
    ("Nippon India Flexi Cap Fund (An open ended dynamic equity scheme investing across large cap,\nmid cap, small cap "
     "stocks)", "Nippon India Flexi Cap Fund"),
    ("SCHEME: UTI - Mid Cap Fund", "UTI - Mid Cap Fund"),
    ("Portfolio of Kotak Large Cap Fund as on 31-Aug-2026", "Kotak Large Cap Fund")])
def test_title_key_ignores_spelling_but_not_the_name(sheet, amfi):
    assert U.title_key(sheet) == U.title_key(amfi)
    assert U.title_key(sheet) != U.title_key(amfi.replace("Fund", "Index Fund").replace("FUND", "INDEX FUND"))


def _navall(rows):
    return pd.DataFrame([dict(amc=a, scheme_name=s, category=c, nav_date=d) for a, s, c, d in rows])


LC, ELSS1, ELSS2 = (U.EQUITY_PREFIX + c for c in ("Large Cap Fund", "ELSS", "ELSS- Tax Saver Fund"))
V1_MAP = pd.DataFrame([dict(role="active", amc="Tata Mutual Fund", scheme_name="Tata Large Cap Fund", fund_id="tata_lc")])


def test_universe_takes_both_elss_spellings_and_explains_what_it_leaves_out():
    now, old = date(2026, 9, 24), date(2022, 1, 14)
    u = U.build_universe(_navall([
        ("Tata Mutual Fund", "Tata Large Cap Fund", LC, now), ("Tata Mutual Fund", "Tata ELSS - Tax Saver Fund", ELSS2, now),
        ("SBI Mutual Fund", "SBI ELSS Tax Saver Fund", ELSS1, now),
        ("Navi Mutual Fund", "NAVI ELSS TAX SAVER NIFTY50 INDEX FUND", ELSS1, now),
        ("HDFC Mutual Fund", "HDFC Long Term Advantage Plan", ELSS1, old),
        ("SBI Mutual Fund", "SBI Banking Fund", U.EQUITY_PREFIX + "Sectoral/ Thematic", now)]), V1_MAP).set_index("scheme_name")
    assert "SBI Banking Fund" not in u.index                                 # sectoral: another AMFI category
    live = u[u.in_universe]
    assert list(live[live.category == "ELSS"].index) == ["SBI ELSS Tax Saver Fund", "Tata ELSS - Tax Saver Fund"]
    assert u.at["Tata Large Cap Fund", "v1_fund_id"] == "tata_lc" and u.at["Tata Large Cap Fund", "benchmark_id"] == "nifty100"
    assert "index scheme" in u.at["NAVI ELSS TAX SAVER NIFTY50 INDEX FUND", "reason"]
    assert "2022-01-14" in u.at["HDFC Long Term Advantage Plan", "reason"]


def test_a_title_that_fits_two_schemes_of_one_amc_is_refused():
    now = date(2026, 9, 24)
    nav = _navall([("Tata Mutual Fund", "Tata Large Cap Fund", LC, now),
                   ("Tata Mutual Fund", "Tata Largecap Fund", "Open Ended Schemes | Other Scheme - FoF Domestic", now)])
    with pytest.raises(U.CoverageError, match="ambiguous"):
        U.check_title_keys(U.build_universe(nav, V1_MAP), nav)
    U.check_title_keys(U.build_universe(nav[:1], V1_MAP), nav[:1])           # alone it is fine
    other = nav.assign(amc=["Tata Mutual Fund", "SBI Mutual Fund"])          # the same words at another AMC do not clash
    U.check_title_keys(U.build_universe(other, V1_MAP), other)


def test_fund_key_survives_an_amfi_respelling():
    assert U.fund_key("SBI LARGE & MIDCAP FUND") == U.fund_key("SBI Large and Mid Cap Fund") == "sbi_large_and_mid_cap_fund"
    assert U.fund_key("Sundaram Large Cap Fund ( Formerly Know as Sundaram Blue Chip Fund)") == "sundaram_large_cap_fund"


def test_committed_universe_has_one_key_per_live_scheme():
    u = pd.read_csv(U.UNIVERSE_CSV, keep_default_na=False)
    live = u[u.in_universe]
    assert live.fund_key.is_unique and set(live.category) == set(U.CATEGORY_ORDER)
    assert not live.assign(k=live.scheme_name.map(U.title_key)).duplicated(["amc_slug", "k"]).any()
    assert (u.loc[~u.in_universe, "reason"] != "").all()


def test_scheme_name_among_the_holdings_is_not_a_title():
    # a fund of funds that owns the ETF: the name sits below the holdings header
    header = ["Name of the Instrument", "ISIN", "Quantity", "Market Value (Rs. in Lakhs)", "% to NAV"]
    idx = {U.title_key("Nippon India ETF Nifty 100"): "etf"}
    assert ingest.find_title([["Nippon India Diversified Equity Flexicap Passive FoF"], header,
                              ["Nippon India ETF Nifty 100", "INF204K014N5", 5, 5.0, 1.0]], idx) is None
    assert ingest.find_title([["Nippon India ETF Nifty 100 (An Open Ended Index ETF)"], header], idx)[0] == "etf"


# ---------------------------------------------------------------- the block ledger
def _sheet(*body):
    return [["Portfolio Statement as on August 31, 2026"],
            ["Name of the Instrument", "ISIN", "Industry", "Quantity", "Market Value (Rs. in Lakhs)", "% to NAV"], *body]


def _parse(grid, fixes=None):
    return ingest.parse_portfolio(grid, CFG, "t", fixes or {}, set())


BANK = ["HDFC Bank Ltd.", HDFCB, "Banks", 100, 600.0, 0.60]
TOTAL = lambda v: ["Total", None, None, None, v, v / 1000]  # noqa: E731
END = ["GRAND TOTAL", None, None, None, 1000.0, 1.0]
REIT_BLOCK = [["(b) Units of Real Estate Investment Trusts (REITs)"],
              ["Embassy Office Parks REIT", EMBASSY, "Realty", 50, 400.0, 0.4]]


def test_reit_units_outside_the_equity_section_are_counted_as_holdings():
    # HDFC Bank 60% + Embassy 40%. Against an index that is all HDFC Bank, active share is 0.40; without the REIT it is 0
    meta, rows = _parse(_sheet(["Equity & Equity related"], BANK, TOTAL(600.0), *REIT_BLOCK, TOTAL(400.0), END))
    assert meta["equity_weight_raw"] == pytest.approx(1.0) and meta["rows_moved"] == 1 and meta["recon_gap_lakh"] == 0
    r = pd.DataFrame(rows).assign(fund_key="f", month="2026-08")
    main, eq, loose, problem = compute.fund_weights(r.itertuples(), "2026-08", compute.Shares(r), {})
    assert problem == "" and loose == 0
    drop = {k for k in main if not B.is_ordinary(k)}
    assert compute.core.active_share(compute.scaled(main, drop), {HDFCB: 1.0}) == pytest.approx(0.40)


@pytest.mark.parametrize("body,why", [
    ([["Equity & Equity related"], BANK, TOTAL(610.0), END], "do not reconcile"),                       # total is 10 higher
    ([["Equity & Equity related"], BANK, TOTAL(600.0), *REIT_BLOCK, TOTAL(450.0), END], "do not reconcile"),   # REIT block off
    ([["Equity & Equity related"], BANK, ["Axis Bank Ltd.", None, "Banks", None, 100.0, 0.1], TOTAL(700.0), END],
     "no quantity"),                                                                                  # a share with no quantity
    ([["Equity & Equity related"], BANK, TOTAL(600.0), ["Debt Instruments"], ["ICICI Bank Ltd.", ICICIB, "Banks", 5, 400.0, 0.4],
      TOTAL(400.0), END], "outside the equity section"),                                              # a share filed as debt
    ([["Equity & Equity related"], BANK, list(BANK), TOTAL(1200.0), END], "listed twice"),            # the same line twice
    ([["Equity & Equity related"], BANK, ["Bandhan Bank Ltd.", HDFCB, "Banks", 7, 50.0, 0.05], TOTAL(650.0), END],
     "different companies")])
def test_a_sheet_that_does_not_prove_its_equity_is_refused(body, why):
    with pytest.raises(PortfolioFormatError, match=why):
        _parse(_sheet(*body))


def test_two_lots_of_one_share_are_added():
    lot = ["HDFC Bank Limited", HDFCB, "Banks", 40, 300.0, 0.30]             # a second lot at its own price
    meta, rows = _parse(_sheet(["Equity & Equity related"], BANK, lot, TOTAL(900.0), END))
    assert sum(r["weight_nav"] for r in rows if r["sec_key"] == HDFCB) == pytest.approx(0.90)


def test_ledger_accepts_a_block_that_only_the_portfolio_total_includes():
    # Tata Apr-2026: the equity total leaves the REIT out, PORTFOLIO TOTAL puts it back (600 + 300 + 50 = 950)
    reit = ["Embassy Office Parks REIT", EMBASSY, "Realty", 50, 300.0, 0.3]
    body = [["Equity & Equity related"], BANK, ["Equity & Equity related"], reit, TOTAL(600.0),
            ["A) Repo", None, None, None, 50.0, 0.05], ["Portfolio total", None, None, None, 950.0, 0.95], END]
    assert _parse(_sheet(*body))[0]["recon_gap_lakh"] == 0
    body[-2] = ["Portfolio total", None, None, None, 650.0, 0.65]            # without that proof the sheet is refused
    with pytest.raises(PortfolioFormatError, match="do not reconcile"):
        _parse(_sheet(*body))


# ---------------------------------------------------------------- weights
def _rows(*items):
    cols = ["section", "derivative_kind", "isin", "instrument_name", "weight_nav", "quantity", "market_value_lakh"]
    r = pd.DataFrame([dict(zip(cols, i)) for i in items], columns=cols)
    r["name_key"] = r.instrument_name.map(ingest.name_key)
    r["sec_key"] = [i or f"NOISIN:{k}" for i, k in zip(r["isin"], r["name_key"])]
    return r.assign(month="2025-12", fund_key="f")


def _weights(r, index=None):
    return compute.fund_weights(r.itertuples(), "2025-12", compute.Shares(r), index or {})


def test_future_maps_to_the_fully_paid_share_not_the_partly_paid_one():
    r = _rows(("equity", None, AIRTEL_PP, "Bharti Airtel Limited", 0.10, 100, 1.5),      # Rs 1,500 a share
              ("equity", None, AIRTEL, "Bharti Airtel Limited", 0.20, 100, 2.0),          # Rs 2,000 a share
              ("equity", None, MOTHERSON_DEB, "Samvardhana Motherson International Ltd.", 0.05, 100, 0.1),
              ("equity", None, MOTHERSON, "Samvardhana Motherson International Ltd.", 0.05, 100, 0.1),
              ("derivative", "stock_future", None, "Bharti Airtel Ltd. 30-DEC-25", 0.03, 100, 2.01),
              ("derivative", "stock_future", None, "Samvardhana Motherson International Ltd DEC-2025", 0.02, 100, 0.1))
    main, eq, loose, problem = _weights(r)
    assert problem == "" and main[AIRTEL] == pytest.approx(0.23) and main[AIRTEL_PP] == pytest.approx(0.10)
    assert main[MOTHERSON] == pytest.approx(0.07) and main[MOTHERSON_DEB] == pytest.approx(0.05)
    assert eq[AIRTEL] == pytest.approx(0.20)                                 # equity_only ignores futures


def test_future_without_a_known_share_stops_the_fund_month():
    r = _rows(("equity", None, HDFCB, "HDFC Bank Ltd.", 0.9, 1, 1.0),
              ("derivative", "stock_future", None, "Zed Ltd DEC-2025", 0.1, 1, 1.0))
    assert "matches no fully paid share" in _weights(r)[3]


def test_index_futures_are_spread_and_other_derivatives_are_only_reported():
    r = _rows(("equity", None, HDFCB, "HDFC Bank Ltd.", 0.90, 100, 1.0),
              ("derivative", "index_future", None, "NIFTY Dec 2025", 0.05, 1, 1.0),
              ("derivative", "index_future", None, "FINNIFTY Dec 2025", -0.004, 1, 1.0),
              ("derivative", "option", None, "NIFTY 25000 Put Mar26", 0.001, 1, 1.0),
              ("equity", None, None, "Larsen & Toubro Ltd. (Call Option)", -0.002, -1, -1.0),
              ("equity", None, None, "Infosys Ltd.", -0.0003, -100, -0.02),                   # a written call without the word
              ("derivative", "stock_future", HDFCB, "HDFC BANK LTD", 0.0005, 100, 0.02))   # Rs 20 against Rs 1,000: a premium
    main, eq, loose, problem = _weights(r, {("ref_nifty50_motilal", "2025-12"): {HDFCB: 0.6, INFY: 0.4}})
    assert problem == "" and main == pytest.approx({HDFCB: 0.93, INFY: 0.02}) and eq == pytest.approx({HDFCB: 0.90})
    assert loose == pytest.approx(0.004 + 0.001 + 0.002 + 0.0003 + 0.0005)
    assert "no ref_nifty50_motilal weights" in _weights(r)[3]                # never dropped silently


@pytest.mark.parametrize("option,status", [(0.0099, "ok"), (0.0101, "excluded")])
def test_more_than_one_percent_in_unallocated_derivatives_excludes(option, status):
    r = _rows(("equity", None, HDFCB, "HDFC Bank Ltd.", 0.9, 1, 1.0),
              ("derivative", "option", None, "NIFTY 25000 Put", option, 1, 1.0))
    meta = pd.DataFrame([dict(fund_key="f", v1_fund_id="", month="2025-12", status="ok", reason="", benchmark_id="b",
                              exposure_gap_lakh=0.0, nav_lakh=100.0),
                         dict(fund_key="f", v1_fund_id="", month="2025-11", status="ok", reason="", benchmark_id="b",
                              exposure_gap_lakh=0.0, nav_lakh=100.0)])
    index = {HDFCB: 0.63, INFY: 0.27, TVS_PREF: 0.10}                        # 70/30 once the preference share is left out
    fm, kept = compute.fund_months(r, meta, {"b": {"2025-12": index}}, {})
    assert fm.status[0] == status and ("above the 1% limit" in fm.reason[0]) == (status == "excluded")
    assert fm.status[1] == "excluded" and "no b benchmark portfolio for 2025-11" in fm.reason[1]
    if status == "ok":                                                       # fund all HDFC Bank: 0.5 x (0.3 + 0.3)
        assert fm.active_share_main[0] == pytest.approx(0.30) and set(kept) == {("f", "2025-12")}


@pytest.mark.parametrize("key,counts", [(HDFCB, True), (EMBASSY, True), ("INE0GGX23010", True), ("US1924461023", True),
                                        ("NOISIN:kwality walls india", True), (AIRTEL_PP, True), (TVS_PREF, False),
                                        (MOTHERSON_DEB, False), ("INE423A20016", False)])
def test_which_securities_count_as_holdings(key, counts):
    assert B.is_ordinary(key) is counts


# ---------------------------------------------------------------- benchmarks
def test_composite_benchmarks_use_the_published_shares():
    parts = {"nifty100": {"A": 0.6, "B": 0.4}, "nifty_midcap150": {"C": 0.5, "D": 0.5}, "nifty_smallcap250": {"E": 1.0}}
    lm, mc = (B.blend(parts, B.COMPOSITES[b]) for b in ("nifty_largemidcap250", "nifty500_multicap_50_25_25"))
    assert lm == pytest.approx({"A": 0.30, "B": 0.20, "C": 0.25, "D": 0.25})
    assert mc == pytest.approx({"A": 0.30, "B": 0.20, "C": 0.125, "D": 0.125, "E": 0.25})
    with pytest.raises(U.CoverageError, match="expected 1"):
        B.blend(parts, {"nifty100": 0.5, "nifty_midcap150": 0.4})


def test_index_scheme_rule_takes_exact_trackers_only():
    amc = {"Motilal Oswal": "Motilal Oswal Mutual Fund", "Nippon India": "Nippon India Mutual Fund", "SBI": "SBI Mutual Fund",
           "DSP": "DSP Mutual Fund", "UTI": "UTI Mutual Fund", "Sundaram": "Sundaram Mutual Fund"}
    names = ["Motilal Oswal Nifty 500 Index Fund", "Nippon India ETF Nifty Midcap 150", "SBI Nifty Small Cap 250 ETF",
             "UTI Nifty Midcap 150 Exchange Traded Fund", "Motilal Oswal Nifty 500 Momentum 50 Index Fund",
             "DSP Nifty Midcap 150 Quality 50 ETF", "Nippon India Nifty 500 Equal Weight Index Fund",
             "Sundaram Nifty 100 Equal Weight Fund", "SBI Nifty100 Low Volatility 30 Index Fund",
             "UTI Nifty 500 Value 50 Index Fund"]
    nav = pd.DataFrame([dict(amc=next(v for k, v in amc.items() if n.startswith(k)), scheme_name=n) for n in names])
    got = B.index_schemes(nav).set_index("scheme_name").index_id
    assert got[~got.str.startswith("ref_")].to_dict() == {
        names[0]: "nifty500", names[1]: "nifty_midcap150", names[2]: "nifty_smallcap250", names[3]: "nifty_midcap150"}


def test_proxy_is_the_middle_portfolio_among_those_with_most_months():
    ids = list(B.INDEX_NAME)
    s = pd.DataFrame([dict(index_id=i, scheme_name=f"{i} {n}", fund_key=f"{i}_{n}", amc_slug="t",
                           v1_fund_id="bandhan_n100" if (i, n) == ("nifty100", "z") else "") for i in ids for n in "xyz"])
    near = {"x": {"A": 0.50, "B": 0.50}, "y": {"A": 0.52, "B": 0.48}, "z": {"A": 0.54, "B": 0.46}}    # y is in the middle
    w = {(f"{i}_{n}", m): near[n] for i in ids for n in "xyz" for m in ("2026-07", "2026-08")}
    pairs = B.proxy_check(w, s)
    assert len(pairs) == 4 * 3 * 2 and pairs.active_share_between.max() == pytest.approx(0.04)
    pick = lambda w: B.select_proxies(w, s, B.proxy_check(w, s)).query("selected").set_index("index_id").scheme_name  # noqa: E731
    assert pick(w)["nifty500"] == "nifty500 y"
    assert pick(w)["nifty100"] == "nifty100 z"                               # V1's proxy, whatever the distances say
    del w["nifty500_y", "2026-08"]
    assert pick(w)["nifty500"] == "nifty500 x"                 # y has fewer months; x and z tie, the first name wins


# ---------------------------------------------------------------- outputs
@pytest.mark.parametrize("months,latest,why", [(9, "2026-08", ""), (12, "2026-07", ""), (12, "2026-06", "more than one month"),
                                               (8, "2026-08", "only 8 reconciled months"), (0, None, "no month reconciled")])
def test_publishable_rule(months, latest, why):
    got = run.why_not_publishable(months, latest, pd.Period("2026-08", "M"))
    assert (got == "") == (why == "") and why in got


def test_positions_cover_the_union_and_use_one_name_per_security():
    def row(fund, month, isin, name, industry):
        return dict(fund_key=fund, month=month, section="equity", sec_key=isin, isin=isin, instrument_name=name,
                    industry=industry)
    rows = pd.DataFrame([row("n500", "2026-08", HDFCB, "HDFC Bank Limited", "Banks"),
                         row("f", "2026-08", HDFCB, "HDFC BANK LTD.", "Banks"),
                         row("f", "2026-08", EMBASSY, "REIT- EMBASSY OFFICE PARKS", "-"),
                         row("g", "2026-08", EMBASSY, "Embassy Office Parks REIT", "Realty"),
                         row("g", "2026-07", INFY, "INFOSYS LTD", "IT")])
    funds = pd.DataFrame([dict(fund_key="f", latest_month="2026-08", publishable=True),
                          dict(fund_key="g", latest_month="2026-08", publishable=False)])
    p = run.positions(funds, {("f", "2026-08"): ({HDFCB: 0.7, EMBASSY: 0.3}, {HDFCB: 0.8, INFY: 0.2})}, rows, "n500")
    assert list(p.columns) == run.POSITION_COLS and set(p.fund_key) == {"f"}
    p = p.set_index("sec_key")
    assert p.active_weight.to_dict() == pytest.approx({HDFCB: -0.1, EMBASSY: 0.3, INFY: -0.2})
    assert p.at[HDFCB, "name"] == "HDFC Bank Limited"                        # the Nifty 500 portfolio's spelling
    assert tuple(p.loc[EMBASSY, ["name", "industry"]]) == ("Embassy Office Parks REIT", "Realty")


def test_run_stops_when_v1_is_not_reproduced(tmp_path):
    v1 = pd.DataFrame([dict(fund_id="tata_lc", month="2026-08", active_share_main=0.40, active_share_equity_only=0.41)])
    v1.to_csv(tmp_path / "v1.csv", index=False)
    fm = v1.rename(columns={"fund_id": "v1_fund_id"}).assign(fund_key="tata_large_cap_fund")
    assert "1/1 fund-months" in run.check_against_v1(fm, tmp_path / "v1.csv")
    with pytest.raises(U.CoverageError, match="tata_lc"):
        run.check_against_v1(fm.assign(active_share_main=0.40 + 2e-9), tmp_path / "v1.csv")
    with pytest.raises(U.CoverageError, match="tata_lc"):                    # a V1 fund-month that went missing
        run.check_against_v1(fm.assign(month="2026-07"), tmp_path / "v1.csv")
    assert "not checked" in run.check_against_v1(fm, tmp_path / "absent.csv")


def test_one_bad_sheet_does_not_cost_the_workbook_and_a_contents_match_is_not_a_portfolio(monkeypatch, tmp_path):
    good = _sheet(["Equity & Equity related"], BANK, TOTAL(600.0), END)
    bad = _sheet(["Equity & Equity related"], BANK, TOTAL(610.0), END)
    listing = [["Scheme list"], ["Good Fund"], ["Unlisted Fund"]]
    sheets = {"Index": ("good", "Good Fund", listing), "S1": ("good", "Good Fund", good), "S2": ("bad", "Bad Fund", bad),
              "Index2": ("ghost", "Ghost Fund", listing)}
    monkeypatch.setattr(ingest, "matching_sheets", lambda *a: sheets)
    metas, rows, contents = ingest.parse_workbook(tmp_path / "book.xlsx", CFG, {}, {}, {})
    got = {m["fund_key"]: (m["status"], m["month"], m["reason"]) for m in metas}
    assert got["good"] == ("ok", "2026-08", "") and got["bad"][:2] == ("excluded", "2026-08")
    assert "prints Rs 610.00 lakh but the rows above it add to Rs 600.00 lakh" in got["bad"][2]
    assert got["ghost"][0] == "excluded" and "no portfolio sheet" in got["ghost"][2]
    assert contents == ["t/book.xlsx[Index]: good"] and {r["fund_key"] for r in rows} == {"good"}
    assert len(sheets) == len(metas) + len(contents)                         # nothing silently missing
