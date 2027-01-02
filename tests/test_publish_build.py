"""Publish step: the bundle built from excerpts of real pipeline outputs (tests/fixtures/publish and tests/fixtures/report,
D-008), with expected values worked by hand from those files. Changed copies are used only to prove that a rule can fail."""
import json
from pathlib import Path

import pandas as pd
import pytest

from src.publish import build, names, verify
from src.publish.build import PublishError
from src.report import numbers

FX = Path(__file__).parent / "fixtures"
PUB, REP = FX / "publish", FX / "report"
STAMP = "2026-12-30T00:00:00Z"


@pytest.fixture()
def inp():
    csv = lambda name: pd.read_csv(PUB / f"{name}.csv")
    uni = pd.read_csv(REP / "reference" / "universe.csv")
    return dict(fund=csv("fund"), fund_month=csv("fund_month"), benchmark=csv("benchmark"),
                proxy_check=csv("proxy_check")[lambda d: d.benchmark_id.isin(["nifty100", "nifty_midcap150"])],
                positions=csv("positions"), fee_drag=csv("fee_drag"), rolling=csv("returns_rolling"),
                v1_monthly=csv("active_share_monthly"), ter=csv("ter_means"),
                cls=pd.read_csv(REP / "analysis" / "fund_classification.csv"),
                floor=pd.read_csv(REP / "analysis" / "passive_reference.csv"),
                universe=uni[uni.fund_id.isin(["uti_lc", "hsbc_lc", "samco_lc"])], inference=None, long_window=None,
                long_comparator=pd.read_csv(REP / "analysis" / "long_window_comparator.csv"), coverage_universe=csv("coverage_universe"),
                key_numbers=numbers.key_numbers(numbers.load(REP / "analysis", REP / "metrics", REP / "reference")),
                last_dates=dict(tri="2026-08-31", ter="2026-08-31", nav="2026-09-24", amfi="2026-09-24"), gates=None, inputs=None,
                former_names={"uti_lc": ["UTI Old Name Fund"]})


@pytest.fixture()
def docs(inp):
    return {d["slug"]: d for d in build.fund_docs(inp)}


# ---------- small helpers

def test_r6_rounds_and_never_writes_nan_or_minus_zero():
    assert build.r6(0.12345678) == 0.123457 and build.r6(float("nan")) is None and build.r6(None) is None
    assert str(build.r6(-0.0000001)) == "0.0"


def test_due_date_is_the_12th_of_the_next_month():
    assert build.due_date("2026-08").isoformat() == "2026-09-12" and build.due_date("2026-12").isoformat() == "2027-01-12"


def test_dumps_puts_one_row_on_one_line_and_refuses_nan():
    s = build.dumps({"a": 1, "rows": [{"x": 1, "y": None}, {"x": 2, "y": "é"}], "empty": []})
    assert '\n  {"x":1,"y":null},\n  {"x":2,"y":"é"}\n' in s and json.loads(s)["empty"] == [] and s.endswith("}\n")
    with pytest.raises(ValueError):
        build.dumps({"a": float("nan")})


# ---------- names and slugs

def test_former_names_come_from_the_expense_ratio_files_once_each_and_oldest_first():
    rows = [("SBI BLUE CHIP FUND", "2025-06-29"), ("SBI Blue Chip Fund", "2025-06-30"), ("SBI Large Cap Fund", "2026-08-31"),
            ("SBI Magnum Equity Fund", "2024-01-01"), ("SBI LARGE CAP FUND (erstwhile Blue Chip Fund)", "2025-07-01")]
    assert names.former_names(rows, "SBI LARGE CAP FUND") == ["SBI Magnum Equity Fund", "SBI Blue Chip Fund"]
    assert names.former_names(rows[2:3], "SBI LARGE CAP FUND") == []


def test_former_names_are_published_for_the_fund_page_and_the_search(docs):
    assert docs["uti-large-cap"]["former_names"] == ["UTI Old Name Fund"]
    assert verify.summary(docs["uti-large-cap"])["former_names"] == ["UTI Old Name Fund"]
    assert all(d["former_names"] == [] for s, d in docs.items() if s != "uti-large-cap")


def test_company_names_are_cleaned_and_one_per_key():
    rows = [("A", "HDFC BANK LTD"), ("A", "HDFC Bank Limited"), ("A", "HDFC Bank Ltd ! ~~"), ("B", "SJVN LTD."),
            ("C", "EQ -JINDAL STAINLESS LTD"), ("D", "Tirrihannah Company Ltd @")]
    assert names.company_names(rows) == {"A": "HDFC Bank", "B": "SJVN", "C": "Jindal Stainless", "D": "Tirrihannah Company"}
    assert names.company_names(rows[::-1]) == names.company_names(rows)          # row order does not matter


def test_fund_names_and_slugs():
    assert names.fund_name("UTI - Flexi Cap Fund.") == "UTI Flexi Cap Fund"
    assert names.slug_for("uti_large_cap_fund") == names.slug_for("UTI - Large Cap Fund") == "uti-large-cap"
    for bad in ("a vs b fund", "", "vs one"):
        with pytest.raises(names.PublishNameError):
            names.slug_for(bad)
    with pytest.raises(names.PublishNameError, match="share the slug"):
        names.unique_slugs({"one": "UTI Large Cap Fund", "two": "uti_large_cap"})


# ---------- one fund

def test_publishes_portfolio_funds_and_large_cap_funds_without_portfolio(docs):
    assert sorted(docs) == ["hsbc-large-cap", "sbi-midcap", "uti-large-cap"]     # Tata Small Cap has 3 months, Samco no history


def test_uti_portfolio_figures(docs):
    d = docs["uti-large-cap"]
    p = d["portfolio"]
    assert (d["name"], d["benchmark"], d["label"]) == ("UTI Large Cap Fund", "Nifty 100", "index_like")
    assert p["active_share"] == 0.352121 and p["overlap"] == 0.647879 and p["active_share_mean"] == 0.342721
    assert p["months"] == 12 and p["positions"] == len(d["holdings"]) == 66 and p["net_assets_crore"] == 12189.1
    assert d["holdings"][0]["name"] == "ICICI Bank" and d["holdings"][0]["w_fund"] == 0.094974
    assert [h["w_fund"] for h in d["holdings"]] == sorted((h["w_fund"] for h in d["holdings"]), reverse=True)
    assert d["provenance"]["file"] == "2026-08__Sebi Exposure as on 31 Aug 2026_final_REVISED.xlsx"


def test_difference_lists_and_totals_add_up_to_active_share(docs):
    d = docs["uti-large-cap"]
    diff, a = d["difference"], d["portfolio"]["active_share"]
    assert diff["overweight"][0]["name"] == "Kotak Mahindra Bank"                # 4.95% held, 2.28% of the index
    assert all(s["w_fund"] == 0 for s in diff["not_held"]) and len(diff["not_held"]) == 10
    t = diff["totals"]
    assert t["more_of_index_stocks"] + t["outside_index"] == pytest.approx(a, abs=2e-6)
    assert t["less_of_held_stocks"] + t["not_held"] == pytest.approx(a, abs=2e-6)
    assert t["outside_index"] == d["portfolio"]["out_of_index_weight"]


def test_month_without_a_file_is_listed_not_dropped(docs):
    m = {x["month"]: x for x in docs["sbi-midcap"]["monthly"]}
    assert len(m) == 12 and docs["sbi-midcap"]["portfolio"]["month"] == "2026-07"
    assert m["2026-08"] == {"month": "2026-08", "status": "missing", "active_share": None,
                            "reason": "No portfolio for this month in the files held"}


def test_excluded_month_keeps_its_reason_and_no_value(inp):
    fm = inp["fund_month"]
    row = (fm.fund_key == "sbi_midcap_fund") & (fm.month == "2025-09")
    fm["reason"] = fm.reason.astype(object)
    fm.loc[row, ["status", "reason", "active_share_main"]] = ["excluded", "does not reconcile", None]
    f, rest = inp["fund"], fm[(fm.fund_key == "sbi_midcap_fund") & (fm.status == "ok")].active_share_main
    f.loc[f.fund_key == "sbi_midcap_fund", ["months_ok", "active_share_mean"]] = [10, rest.mean()]
    d = next(d for d in build.fund_docs(inp) if d["slug"] == "sbi-midcap")
    assert d["monthly"][0] == {"month": "2025-09", "status": "excluded", "active_share": None, "reason": "does not reconcile"}
    ex = build.meta_doc(inp, build.fund_docs(inp), STAMP)["exclusions"]["fund_months"]
    assert ex == [{"name": "SBI Midcap Fund", "slug": "sbi-midcap", "category": "Mid Cap", "reason": "does not reconcile",
                   "months": ["2025-09"]}]


def test_fees_are_fractions_with_the_comparator_named(docs):
    f = docs["uti-large-cap"]["fees"]
    assert f["comparator"] == "Bandhan Nifty 100 Index Fund"
    assert f["regular"] == {"ter": 0.017754, "comparator_ter": 0.006171, "gap": 0.011584, "rs_per_lakh": 2313.53, "days": 729}
    assert f["direct"]["gap"] == 0.008611 and f["all_regular_investors"]["gap_crore_per_year"] == 128.04
    assert f["all_regular_investors"]["assets_first"] == "2026-01"          # Q4 FY26, as in the column name


def test_returns_show_the_difference_only_and_null_tests_until_inference_exists(docs):
    r = docs["uti-large-cap"]["returns"]["regular"]
    assert r["24m"]["excess"] == -0.015712 and r["12m"]["excess"] == -0.031506
    assert r["24m"]["fund_return"] is None and r["24m"]["comparator_return"] is None
    assert r["24m"]["q"] is None and r["24m"]["distinguishable"] is None and r["long"] is None
    assert r["rolling_12m"] == {"windows": 24, "behind": 18}                     # the memo: behind in 18 of 24


def test_inference_and_long_window_are_merged(inp):
    row = dict(n_obs=491, mean_daily_excess=0, excess_ann_arith=0, nw_lags=5, t_nw=-0.97, p_nw=0.33, q_bh=0.9,
               significant_5pct_bh=False, family="f", family_size=32)
    inp["inference"] = pd.DataFrame([dict(fund_id=f, plan=p, window=w, **row) for f in ("uti_lc", "hsbc_lc")
                                     for p in ("regular", "direct") for w in ("12m", "24m")])
    base = dict(comparator_fund_id="axis_n100", comparator_label="Axis Nifty 100 Index Fund", start="2021-08-31",
                end="2026-08-31")
    good = dict(years=5.0, n_obs=1228, fund_return_ann=0.07, comparator_return_ann=0.08, excess_ann=-0.01, tracking_error=0.03,
                t_nw=-0.8, p_nw=0.4, q_bh=0.7, significant_5pct_bh=False, status="ok", reason=None)
    short = dict.fromkeys(good) | dict(status="insufficient_history", reason="starts too late")
    inp["long_window"] = pd.DataFrame([dict(fund_id=f, plan=p, **base, **(good if f == "uti_lc" else short))
                                       for f in ("uti_lc", "hsbc_lc") for p in ("regular", "direct")])
    d = {x["slug"]: x["returns"]["regular"] for x in build.fund_docs(inp) if x["returns"]}
    assert d["uti-large-cap"]["24m"]["distinguishable"] is False and d["uti-large-cap"]["24m"]["tests"] == 32
    assert d["uti-large-cap"]["long"]["comparator_return"] == 0.08 and d["uti-large-cap"]["long"]["tests"] == 1
    assert d["hsbc-large-cap"]["long"]["status"] == "not_available" and d["hsbc-large-cap"]["long"]["reason"] == "starts too late"
    assert build.headline(inp, build.fund_docs(inp))["distinguishable_24m"] == 0


def test_funds_outside_large_cap_have_explicit_nulls(docs):
    d = docs["sbi-midcap"]
    assert d["fees"] is None and d["returns"] is None and d["label"] is None
    h = docs["hsbc-large-cap"]
    assert h["portfolio"] is None and h["holdings"] == [] and h["label"] is None and h["fees"] and h["returns"]


def test_label_is_for_large_cap_only():
    assert build.label_for(0.39, "Large Cap") == "index_like" and build.label_for(0.40, "Large Cap") == "more_active"
    assert build.label_for(0.10, "Mid Cap") is None and build.label_for(float("nan"), "Large Cap") is None


# ---------- the release

def test_meta_figures(inp):
    m = build.meta_doc(inp, build.fund_docs(inp), STAMP)
    assert m["release"] == "2026-08" and m["as_of"] == "2026-08-31"
    assert m["next_release"] == {"month": "2026-09", "due": "2026-10-12"}
    assert m["headline"]["index_like_fee_gap_min"] == 0.0083 and m["headline"]["index_like_fee_gap_crore_per_year"] == 1783
    n100 = next(b for b in m["benchmarks"] if b["benchmark_id"] == "nifty100")["check"]
    assert n100["largest"] == 0.00634 and n100["month"] == "2025-10" and n100["pairs"] == 3
    assert m["checks"] == {"status": "not_run", "checks": []} and m["measured_twice"]["fund_months"] == 12
    assert {f["name"] for f in m["exclusions"]["funds"]} == {"Tata Small Cap Fund", "Samco Large Cap Fund"}
    assert "0.63 percentage points" in m["limitations"][0]
    # one published fund has 12 measured months and one 11; the third fund's 3 months are not shown on the site
    assert (m["counts"]["fund_months_used"], m["counts"]["fund_months_of_funds_not_published"]) == (23, 3)


def test_limits_say_which_funds_are_missing_and_what_the_long_comparison_is_against(inp):
    """coverage_universe.csv (excerpt): 6 live funds, 2 of them held. The other 4 are two of UTI, of which one fund is here, and
    two of houses that are not here; the wound-up scheme does not count. long_window_comparator.csv: the index fund trailed the
    index by 0.9133 and 0.2190 points."""
    inp["long_window"] = pd.read_csv(REP / "analysis" / "long_window.csv")
    text = " ".join(build.limitations(build.benchmark_table(inp), build.fund_docs(inp), inp))
    assert "4 equity funds in these categories are missing: 2 because no file of their fund house has been collected, and 2 " in text
    assert "(1 house)" in text and "chosen by their assets inside the period measured" in text
    assert "0.91 percentage points a year behind the index in its regular plan and 0.22 in its direct plan" in text
    inp["long_comparator"] = None
    assert "comparison is with" not in " ".join(build.limitations(build.benchmark_table(inp), build.fund_docs(inp), inp))


def test_bundle_passes_its_own_verifier_and_repeats_byte_for_byte(inp, tmp_path):
    files = build.bundle(inp, STAMP)
    # the fixture holds 1 of the memo's 17 classified funds, so the label counts are the only expected complaint
    files["manifest.json"] = build.manifest(files, None)
    for p, t in files.items():
        (tmp_path / p).parent.mkdir(exist_ok=True)
        (tmp_path / p).write_text(t, encoding="utf-8", newline="\n")
    assert verify.check(tmp_path, allow_unchecked=True) == ["meta.json: the headline label counts do not match funds.json"]
    assert build.bundle(inp, STAMP)["funds.json"] == files["funds.json"]
    assert build._kept_timestamp(build.bundle(inp, "2027-01-01T00:00:00Z"), tmp_path) == STAMP      # nothing changed: stamp kept
    inp["fund_month"].loc[0, "source_file"] = "renamed.xlsx"
    inp["fund"].loc[inp["fund"].fund_key == "uti_large_cap_fund", "amc"] = "Another House"
    assert build._kept_timestamp(build.bundle(inp, "2027-01-01T00:00:00Z"), tmp_path) is None


def test_broken_bundle_is_never_written(inp, tmp_path):
    files = build.bundle(inp, STAMP)
    files["manifest.json"] = build.manifest(files, None)
    (tmp_path / "v1").mkdir()
    (tmp_path / "v1" / "old.txt").write_text("kept")
    with pytest.raises(PublishError, match="own checks"):
        build.write(files, tmp_path / "v1")
    assert [p.name for p in tmp_path.iterdir()] == ["v1"] and (tmp_path / "v1" / "old.txt").exists()


# ---------- inputs that must stop the build

@pytest.mark.parametrize("change, message", [
    (lambda i: i["fund"].loc.__setitem__((slice(None), "active_share_mean"), 0.5), "disagree on active share"),
    (lambda i: i["positions"].loc.__setitem__((i["positions"].fund_key == "uti_large_cap_fund", "w_bench"), 0.01),
     "do not sum to 1"),
    (lambda i: i["fee_drag"].loc.__setitem__((slice(None), "gap_pp_direct_vs_bandhan"), 0.1), "do not reproduce the gap"),
    (lambda i: i["v1_monthly"].loc.__setitem__((slice(None), "active_share_main"), 0.9), None),
])
def test_contradicting_inputs_stop_the_build(inp, change, message):
    change(inp)
    if message is None:
        with pytest.raises(PublishError, match="coverage and V1 disagree"):
            build.v1_check(inp)
    else:
        with pytest.raises(PublishError, match=message):
            build.fund_docs(inp)


def test_strict_mode_needs_the_release_checks(tmp_path):
    with pytest.raises(PublishError, match="gates.json is missing"):
        build._ops(tmp_path, strict=True)
    assert build._ops(tmp_path, strict=False) == {"gates": None, "inputs": None}
    ops = tmp_path / "ops"
    ops.mkdir()
    gate = dict(id="G1", label="Coverage", status="fail", detail="", value=None, limit=None)
    write = lambda n, d: (ops / n).write_text(json.dumps(d))
    write("inputs_manifest.json", dict(release="2026-08", n_files=2, combined_sha256="a" * 64))
    write("gates.json", dict(release="2026-07", status="pass", gates=[]))
    with pytest.raises(PublishError, match="is for release 2026-07"):
        build._ops(tmp_path, strict=True)
    write("gates.json", dict(release="2026-08", status="fail", gates=[gate]))
    with pytest.raises(PublishError, match="did not pass: G1 Coverage"):
        build._ops(tmp_path, strict=False)                                       # a failed check stops a preview as well
    write("gates.json", dict(release="2026-08", status="pass", gates=[gate | dict(status="warn")]))
    assert build.gates_block(build._ops(tmp_path, strict=True)["gates"])["checks"][0]["status"] == "warn"
