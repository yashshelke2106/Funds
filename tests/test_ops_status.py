"""What `status` reports as missing and what it tells the owner to do. Small hand-built inputs (D-008)."""
import json
from datetime import date

import pandas as pd
import pytest

from src import config
from src.ops import status

D = date


@pytest.fixture(autouse=True)
def release(monkeypatch, tmp_path):
    for k, v in dict(RELEASE="2026-11", ROOT=tmp_path, NAV_START=D(2023, 12, 1), WINDOW_START=D(2024, 12, 1),
                     HOLDINGS_START=D(2025, 12, 1), WINDOW_END=D(2026, 11, 30), RAW_TER_API=tmp_path).items():
        monkeypatch.setattr(config, k, v)


def days(first, last):
    return list(pd.bdate_range(first, last).date)


def test_tri_ranges_to_download():
    start, last_trading_day = config.NAV_START, D(2026, 11, 30)
    full = days("2023-12-01", "2026-11-30")
    assert status.tri_gaps(full, start, last_trading_day) == []
    assert status.tri_gaps([], start, last_trading_day) == [(D(2023, 12, 1), D(2026, 11, 30))]
    # V1's files end on 31-Aug-2026: exactly September to November is missing
    assert status.tri_gaps(days("2023-09-01", "2026-08-31"), start, last_trading_day) == [(D(2026, 9, 1), D(2026, 11, 30))]
    # one lost month in the middle; a single missing last trading day; a four-day holiday weekend is not a gap
    hole = [d for d in full if not D(2025, 5, 1) <= d <= D(2025, 5, 31)]
    assert status.tri_gaps(hole, start, last_trading_day) == [(D(2025, 5, 1), D(2025, 6, 1))]
    assert status.tri_gaps(full[:-1], start, last_trading_day) == [(D(2026, 11, 28), D(2026, 11, 30))]
    assert status.tri_gaps([d for d in full if d not in (D(2025, 8, 15), D(2025, 8, 18))], start, last_trading_day) == []


def test_tri_downloads_are_at_most_one_year_each():
    assert status.one_year_parts(D(2023, 9, 1), D(2026, 8, 31)) == [
        (D(2023, 9, 1), D(2024, 8, 31)), (D(2024, 9, 1), D(2025, 8, 31)), (D(2025, 9, 1), D(2026, 8, 31))]
    assert status.one_year_parts(D(2026, 9, 1), D(2026, 11, 30)) == [(D(2026, 9, 1), D(2026, 11, 30))]


def test_missing_portfolios_are_listed_by_fund_house_under_one_address(tmp_path):
    needed = pd.DataFrame([("hdfc_lc", "HDFC Large Cap Fund", "HDFC Mutual Fund"),
                           ("bandhan_lc", "Bandhan Large Cap Fund", "Bandhan Mutual Fund"),
                           ("bandhan_n100", "Bandhan Nifty 100 Index Fund", "Bandhan Mutual Fund"),
                           ("sbi_lc", "SBI Large Cap Fund", "SBI Mutual Fund")], columns=["fund_id", "scheme_name", "amc"])
    f = tmp_path / "sbi" / "x.csv"
    have = pd.DataFrame([(tmp_path / "h.xlsx", "2026-10", "hdfc_lc", []), (tmp_path / "h2.xlsx", "2026-11", "hdfc_lc", []),
                         (tmp_path / "b.xlsx", "2026-10", "bandhan_lc", []), (f, "2026-10", "sbi_lc", []),
                         (tmp_path / "bad.csv", "2026-11", "sbi_lc", ["equity rows differ"]), (f, "2026-09", "sbi_lc", [])],
                        columns=["path", "month", "fund_id", "problems"])
    c = status.portfolios(have, needed, ["2026-10", "2026-11"])
    assert c.have.startswith("4 of 8 fund-months")
    downloads, bad = c.todo
    assert downloads.count(config.AMFI_PORTFOLIO_PAGE) == 1 and "inbox" in downloads and "due by 10-Dec-2026" in downloads
    assert downloads.splitlines()[-3:] == [
        "     Bandhan Mutual Fund: Nov-2026  (Bandhan Large Cap Fund)",
        "     Bandhan Mutual Fund: Oct-2026, Nov-2026  (Bandhan Nifty 100 Index Fund)",
        "     SBI Mutual Fund: Nov-2026  (SBI Large Cap Fund)"]           # HDFC is complete, so it is not listed
    assert bad == "Replace or archive bad.csv: equity rows differ"


def test_two_files_for_one_fund_month_are_pointed_out(tmp_path):
    needed = pd.DataFrame([("sbi_lc", "SBI Large Cap Fund", "SBI Mutual Fund")], columns=["fund_id", "scheme_name", "amc"])
    have = pd.DataFrame([(tmp_path / n, "2026-11", "sbi_lc", []) for n in ("a.csv", "b.csv")],
                        columns=["path", "month", "fund_id", "problems"])
    c = status.portfolios(have, needed, ["2026-11"])
    assert len(c.todo) == 1 and "Two files are filed for sbi_lc 2026-11" in c.todo[0] and "a.csv and b.csv" in c.todo[0]


def test_ter_months_cached_too_early_are_fetched_again(tmp_path, monkeypatch):
    monkeypatch.setattr(status.ter_api, "window_months", lambda: ["2026-10", "2026-11"])
    monkeypatch.setattr(status.ter_api, "LARGE_CAP_CATS", {15: "x"})
    names = ["Complete", "Early", "Short", "New", "Stopped", "Never"]
    sm = pd.DataFrame({"amc": names, "role": "active"})
    (tmp_path / "populate-mf.json").write_text(json.dumps([{"mfName": n, "mfId": i} for i, n in enumerate(names)]))

    def page(mf, month, last_day, total=None):
        d = tmp_path / f"mf_{mf}" / month / "cat_15"
        d.mkdir(parents=True)
        rows = [{"TER_Date": f"{last_day}T00:00:00.000Z"}] if last_day else []
        (d / "p001.json").write_text(json.dumps({"data": rows, "meta": {
            "page": 1, "pageSize": 100, "pageCount": 1, "total": len(rows) if total is None else total}}))
    page(0, "2026-10", "2026-10-31"); page(0, "2026-11", "2026-11-27")               # 3 days: a weekend before month end
    page(1, "2026-10", "2026-10-31"); page(1, "2026-11", "2026-11-26")               # fetched on 26-Nov
    page(2, "2026-10", "2026-10-31", total=2); page(2, "2026-11", "2026-11-30")      # a fetch that died between pages
    page(3, "2026-10", None); page(3, "2026-11", "2026-11-30")                       # launched in November
    page(4, "2026-10", "2026-10-31"); page(4, "2026-11", None)                       # asked before AMFI had any November row
    page(5, "2026-10", "2026-10-31")
    missing, again = status.ter_gaps(sm)
    assert missing == [(5, "2026-11", 15)]
    assert sorted(again) == [(1, "2026-11", 15), (2, "2026-10", 15), (4, "2026-11", 15)]


def test_exit_code_and_numbered_actions(monkeypatch, capsys):
    monkeypatch.setattr(status, "checks", lambda: [status.Check("a", "all"), status.Check("b", "some", ["do this", "then that"])])
    assert status.run() == 1
    out = capsys.readouterr().out
    assert "  ok   a" in out and "  GAP  b" in out and "  1. do this" in out and "  2. then that" in out
    monkeypatch.setattr(status, "checks", lambda: [status.Check("a", "all")])
    assert status.run() == 0 and "complete" in capsys.readouterr().out


def test_a_missing_snapshot_is_explained_before_anything_else(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RAW_AMFI", tmp_path)
    found = status.checks()
    assert [c.source for c in found] == ["AMFI snapshots"] and "cannot be downloaded again" in found[0].todo[0]
