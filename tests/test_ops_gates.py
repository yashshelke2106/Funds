"""Release gates on a small hand-built set of pipeline outputs (D-008): all nine pass on it, and each gate has at least
one change that makes it fail. Two headline funds, one eligible fund without a parser, the benchmark fund and one ETF."""
import json
import types

import pandas as pd
import pytest

from src import config
from src.ops import filed, gates, inputs, scope
from src.ops.steps import BUILD_STEPS

MONTHS = [str(p) for p in pd.period_range("2025-09", "2026-08", freq="M")]
HEAD = ["hdfc_lc", "sbi_lc"]


class Tree:
    def __init__(self, root):
        self.root = root

    def write(self, rel, df):
        p = self.root / "data" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(p, index=False) if p.suffix == ".parquet" else df.to_csv(p, index=False)

    def edit(self, rel, fn):
        """Change one output file in place: fn receives the table and returns the new one."""
        self.write(rel, fn(gates.table(rel)))

    def edit_json(self, rel, **change):
        p = self.root / rel
        p.write_text(json.dumps({**json.loads(p.read_text()), **change}))

    def publish(self, release, funds):
        p = self.root / "site" / "data" / "v1" / "funds.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"release": release, "funds": [
            {"slug": s, "label": label, "portfolio": {"active_share_mean": a}} for s, label, a in funds]}))


@pytest.fixture
def tree(tmp_path, monkeypatch):
    d = tmp_path / "data"
    for name, path in dict(ROOT=tmp_path, DATA=d, OPS=d / "ops", REFERENCE=d / "reference", RELEASE="2026-08",
                           RAW_PORTFOLIOS=d / "raw" / "portfolios").items():
        monkeypatch.setattr(config, name, path)
    (tmp_path / "raw.txt").write_text("raw")
    config.RAW_PORTFOLIOS.mkdir(parents=True)
    monkeypatch.setattr(filed, "table", lambda: pd.DataFrame({"path": [], "month": []}))
    monkeypatch.setattr(inputs, "input_files", lambda: [("nav", tmp_path / "raw.txt")])
    monkeypatch.setitem(__import__("sys").modules, "src.publish.names",
                        types.SimpleNamespace(slug_for=lambda k: k.replace("_", "-")))
    t = Tree(tmp_path)
    t.write("reference/universe.csv", pd.DataFrame({
        "fund_id": HEAD + ["baroda_bnp_paribas_lc", "bandhan_n100"], "role": ["active"] * 3 + ["index"],
        "amc": ["HDFC Mutual Fund", "SBI Mutual Fund", "Baroda BNP Paribas Mutual Fund", "Bandhan Mutual Fund"],
        "scheme_name": "x", "direct_code": [1, 3, 5, 7], "regular_code": [2, 4, 6, 8], "eligible": True}))
    t.write("reference/reference_portfolios.csv", pd.DataFrame({
        "fund_id": ["ref_nifty50_motilal"], "scheme_name": ["x"], "amc_slug": ["motilal_oswal"]}))
    t.write("reference/benchmark_proxy_selection.csv", pd.DataFrame({
        "fund_id": ["bandhan_n100", "axis_n100"], "tracking_error_ann": [0.0003, 0.002],
        "selected_as_weight_proxy": [True, False]}))
    needed = HEAD + ["bandhan_n100", "ref_nifty50_motilal"]
    fm = pd.DataFrame([(f, m) for f in needed for m in MONTHS], columns=["fund_id", "month"])
    t.write("interim/portfolio_meta.parquet", fm.assign(equity_mv_sum_lakh=100.0, reported_equity_total_lakh=100.5))
    days = ["2026-08-28", "2026-08-31"]                                   # Friday, Monday: the last two weekdays
    nav = pd.DataFrame([(c, x) for c in range(1, 9) for x in days], columns=["scheme_code", "nav_date"])
    t.write("interim/nav.parquet", nav)
    t.write("interim/benchmark_tri.parquet", pd.DataFrame({"date": days}))
    plans = [(f, p) for f in HEAD + ["baroda_bnp_paribas_lc", "bandhan_n100"] for p in ("regular", "direct")]
    t.write("interim/ter_daily.parquet", pd.DataFrame(plans, columns=["fund_id", "plan"]).assign(ter_date="2026-08-31"))
    t.write("quality/ter_coverage.csv", pd.DataFrame({"status": ["complete"] * 199 + ["partial"]}))
    for n in ("holdings_issues", "nav_issues", "nav_crosscheck_issues"):
        t.write(f"quality/{n}.csv", pd.DataFrame({"check": ["foreign_equity_isin"], "severity": ["flag"]}))
    t.write("metrics/fund_summary.csv", pd.DataFrame({
        "fund_id": HEAD + ["baroda_bnp_paribas_lc"], "role": "active", "eligible": True,
        "months_with_holdings": [12, 12, None], "regular_aaum_lakh": [60.0, 36.0, 4.0]}))
    h = fm[fm.fund_id.isin(HEAD)]
    t.write("metrics/active_share_monthly.csv", h.assign(active_share_main=0.31, active_share_equity_only=0.32))
    t.write("analysis/monthly_decomposition.csv", h.assign(active_share=0.31, out_of_index_weight=0.10))
    t.write("analysis/fund_classification.csv", pd.DataFrame({"fund_id": HEAD, "class_main": ["closet", "truly_active"]}))
    keys = {"hdfc_lc": "hdfc_large_cap", "sbi_lc": "sbi_large_cap", None: "sbi_mid_cap"}
    t.write("coverage/fund.csv", pd.DataFrame({"fund_key": list(keys.values()), "v1_fund_id": list(keys), "publishable": True,
                                               "active_share_mean": [0.31, 0.31, 0.60]}))
    cov = pd.DataFrame([(k, m) for k in keys.values() for m in MONTHS], columns=["fund_key", "month"])
    t.write("coverage/fund_month.csv", cov.assign(status="ok", active_share_main=0.31, active_share_equity_only=0.32,
                                                  out_of_index_weight=0.10))
    (d / "ops").mkdir(parents=True)
    (d / "ops" / "run.json").write_text(json.dumps({"release": "2026-08", "git_sha": "abc", "git_dirty": False, "steps": [
        {"step": s, "status": "pass", "seconds": 1} for s in BUILD_STEPS]}))
    inputs.write()
    return t


def status(gate):
    return gates.evaluate({i: check for i, _, check in gates.GATES}[gate])


def test_all_gates_pass_on_a_good_build_and_the_file_has_the_agreed_shape(tree):
    assert gates.run() == 0
    out = json.loads((config.OPS / "gates.json").read_text(encoding="utf-8"))
    assert set(out) == {"release", "status", "checked_at", "gates"} and out["status"] == "pass"
    assert [g["id"] for g in out["gates"]] == [f"G{i}" for i in range(1, 10)]
    assert all(set(g) == {"id", "label", "status", "detail", "value", "limit"} and g["status"] == "pass" for g in out["gates"])


def _set(col, value, where=lambda d: d.index == 0):
    def fn(d):
        d = d.copy()
        d.loc[where(d), col] = value
        return d
    return fn


def _drop_months(which):
    """Mark some months of the coverage-only fund as excluded."""
    return _set("status", "excluded", lambda d: (d.fund_key == "sbi_mid_cap") & which(d.month))


FAILURES = [
    ("G2", "quality/nav_crosscheck_issues.csv", _set("severity", "fail"), "nav_crosscheck_issues"),
    ("G3", "interim/portfolio_meta.parquet", lambda d: d.iloc[1:], "missing: hdfc_lc 2025-09"),
    ("G3", "interim/portfolio_meta.parquet", _set("equity_mv_sum_lakh", 98.9), "do not reconcile: hdfc_lc 2025-09"),
    ("G3", "interim/portfolio_meta.parquet", _set("reported_equity_total_lakh", None), "do not reconcile"),
    ("G4", "metrics/fund_summary.csv", _set("months_with_holdings", 11), "1 of 3 eligible funds"),
    ("G5", "interim/benchmark_tri.parquet", lambda d: d.iloc[:1], "TRI ends 2026-08-28, the last trading day is 2026-08-31"),
    ("G5", "interim/nav.parquet", lambda d: d.drop(index=1), "NAV ends early for schemes 1"),
    ("G5", "interim/ter_daily.parquet", _set("ter_date", "2026-08-27"), "TER ends early for hdfc_lc regular"),
    ("G5", "quality/ter_coverage.csv", _set("status", "missing", lambda d: d.index < 3), "TER covers only 98.5%"),
    ("G6", "reference/benchmark_proxy_selection.csv", _set("tracking_error_ann", 0.0011), "0.110% a year"),
    ("G6", "reference/benchmark_proxy_selection.csv", _set("selected_as_weight_proxy", False), "0 index funds are selected"),
    ("G7", "metrics/active_share_monthly.csv", _set("active_share_main", 1.01), "hdfc_lc 2025-09"),
    ("G7", "analysis/monthly_decomposition.csv", _set("out_of_index_weight", 0.32), "hdfc_lc 2025-09"),
    ("G7", "coverage/fund_month.csv", _set("active_share_main", None), "hdfc_large_cap 2025-09"),
    ("G8", "coverage/fund_month.csv", _set("active_share_main", 0.3100001), "differs from the V1 active shares by up to 1e-07"),
    ("G8", "coverage/fund_month.csv", lambda d: d.iloc[1:], "no single matching coverage row for hdfc_lc 2025-09"),
    ("G8", "coverage/fund_month.csv", _drop_months(lambda m: m < "2026-01"), "without enough recent months: sbi_mid_cap"),
    ("G8", "coverage/fund_month.csv", _drop_months(lambda m: m > "2026-06"), "without enough recent months: sbi_mid_cap"),
]


@pytest.mark.parametrize("gate,rel,change,message", FAILURES)
def test_each_gate_can_fail(tree, gate, rel, change, message):
    tree.edit(rel, change)
    r = status(gate)
    assert r.status == "fail" and message in r.detail, r


def test_g8_threshold_is_nine_months(tree):
    tree.edit("coverage/fund_month.csv", _drop_months(lambda m: m < "2025-12"))
    assert status("G8").status == "pass"                                  # 9 months left, the latest is August


@pytest.mark.parametrize("change,message", [
    (dict(release="2026-07"), "the last run built 2026-07, not 2026-08"),
    (dict(steps=[{"step": "report", "status": "pass"}]), "not in the last run: universe, nav"),
    (dict(steps=[{"step": s, "status": "fail" if s == "test" else "pass"} for s in BUILD_STEPS]), "failed: test"),
])
def test_g1_needs_every_step_of_this_release_to_pass(tree, change, message):
    tree.edit_json("data/ops/run.json", **change)
    assert status("G1").status == "fail" and message in status("G1").detail


def test_g1_fails_when_an_input_changes_after_the_build(tree):
    (tree.root / "raw.txt").write_text("a revised file")
    r = status("G1")
    assert r.status == "fail" and "input changed since the build: raw.txt" in r.detail


def test_g1_fails_when_a_portfolio_of_the_window_is_filed_after_the_build(tree, monkeypatch):
    new = [config.RAW_PORTFOLIOS / "sbi" / f"{m}__revised.csv" for m in ("2026-08", "2026-09")]
    monkeypatch.setattr(filed, "table", lambda: pd.DataFrame({"path": new, "month": ["2026-08", "2026-09"]}))
    r = status("G1")                                                      # September is outside this window: not listed
    assert r.status == "fail" and "2026-08__revised.csv" in r.detail and "2026-09" not in r.detail


def test_g1_fails_when_the_calculation_code_was_edited_after_the_build(tree):
    code = tree.root / "sql" / "marts" / "x.sql"
    code.parent.mkdir(parents=True)
    code.write_text("SELECT 1")
    r = status("G1")
    assert r.status == "fail" and "the calculation code changed since the build" in r.detail


@pytest.mark.parametrize("change,message", [
    (lambda t: t.edit("coverage/fund.csv", lambda d: d.iloc[:-1]), "output changed since the build: data/coverage/fund.csv"),
    (lambda t: (t.root / "data" / "quality" / "nav_issues.csv").unlink(), "output gone since the build: data/quality/nav_issues.csv"),
    (lambda t: t.write("analysis/extra.csv", pd.DataFrame({"a": [1]})), "output added since the build: data/analysis/extra.csv"),
])
def test_g1_fails_when_an_output_table_is_touched_after_the_build(tree, change, message):
    change(tree)
    assert status("G1").status == "fail" and message in status("G1").detail


def test_g5_ignores_the_year_end_nav_of_31_march(tree, monkeypatch):
    # 31-Mar-2026: 74 of 76 schemes published a NAV although the market was closed (D-014)
    monkeypatch.setattr(config, "WINDOW_END", pd.Timestamp("2026-03-31").date())
    nav = pd.DataFrame({"scheme_code": [1, 2, 1, 2], "nav_date": ["2026-03-30", "2026-03-30", "2026-03-31", "2026-03-31"]})
    assert gates.last_trading_day(nav, {1, 2}) == pd.Timestamp("2026-03-30")


PUBLISHED = [("hdfc-large-cap", "index_like", 0.31), ("sbi-large-cap", "more_active", 0.31), ("sbi-mid-cap", None, 0.60)]


@pytest.mark.parametrize("change,expected,message", [
    ({}, "pass", "0 of 3 funds moved"),
    ({"sbi-mid-cap": (None, 0.56)}, "pass", "0 of 3"),                            # 0.04 is within the 0.05 limit
    ({"sbi-mid-cap": (None, 0.54)}, "fail", "sbi-mid-cap 0.54 -> 0.60"),          # 1 of 3 funds is more than 25%
    ({"sbi-large-cap": ("index_like", 0.31)}, "fail", "sbi-large-cap index_like -> more_active"),
])
def test_g9_reports_funds_that_moved(tree, change, expected, message):
    tree.publish("2026-07", [(s, *change.get(s, (label, a))) for s, label, a in PUBLISHED])
    r = status("G9")
    assert r.status == expected and message in r.detail


def test_g9_only_warns_when_few_funds_moved(tree):
    more = pd.DataFrame({"fund_key": [f"f{i}" for i in range(9)], "publishable": True, "active_share_mean": 0.5})
    tree.edit("coverage/fund.csv", lambda d: pd.concat([d, more]))
    tree.publish("2026-07", PUBLISHED[:2] + [("sbi-mid-cap", None, 0.40)] + [(f"f{i}", None, 0.5) for i in range(9)])
    r = status("G9")
    assert r.status == "warn" and "1 of 12 funds moved" in r.detail


def test_g9_refuses_to_replace_a_newer_release_and_compares_the_same_one(tree):
    tree.publish("2026-09", PUBLISHED)
    assert status("G9").status == "fail" and "take it back" in status("G9").detail
    tree.publish("2026-08", PUBLISHED)
    assert status("G9").status == "pass"
    tree.edit("coverage/fund.csv", lambda d: d[d.fund_key != "sbi_mid_cap"])
    assert status("G9").status == "warn" and "no longer published: sbi-mid-cap" in status("G9").detail


@pytest.mark.parametrize("gate,rel", [
    ("G1", "ops/run.json"), ("G1", "ops/inputs_manifest.json"), ("G2", "quality/nav_issues.csv"),
    ("G3", "interim/portfolio_meta.parquet"), ("G4", "metrics/fund_summary.csv"), ("G5", "interim/ter_daily.parquet"),
    ("G6", "reference/benchmark_proxy_selection.csv"), ("G7", "analysis/monthly_decomposition.csv"),
    ("G8", "coverage/fund.csv")])
def test_a_missing_file_fails_its_gate_and_names_it(tree, gate, rel):
    (tree.root / "data" / rel).unlink()
    r = status(gate)
    assert r.status == "fail" and "missing input" in r.detail and rel.split("/")[1] in r.detail
    assert str(tree.root) not in r.detail                                 # no local path in a file that may be published


def test_an_unreadable_published_file_fails_g9(tree):
    tree.publish("2026-07", PUBLISHED)
    (tree.root / "site" / "data" / "v1" / "funds.json").write_text("{}")
    assert status("G9").status == "fail" and "could not be checked" in status("G9").detail


def test_needed_funds_are_the_parsed_amcs_one_proxy_and_the_two_etfs():
    f = scope.needed_funds()                                              # on the committed reference files
    assert (f.role == "benchmark").sum() == 1 and f.amc_slug.map(scope.has_parser).all()
    assert set(f.fund_id[f.role == "reference"]) == {"ref_nifty50_motilal", "ref_niftybank_nippon"}
    assert f.set_index("fund_id").amc["ref_nifty50_motilal"] == "Motilal Oswal Mutual Fund"
