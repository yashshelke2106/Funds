"""Generated report pages (D-063): field references, filters, the numbers written on pages (on small invented
exports), and the checks that stop a page from pointing at a measure or column the model does not have."""
import json

import pytest

from src.export import pbip, pbip_report as pr
from src.export.pbip_report import ReportError

DIM_FUND = """fund_id,role,eligible,has_holdings,fund_label,class_main,active_share_main_mean,excess_regular_24m,excess_regular_12m,stable_band_low,stable_band_high,regular_aaum_crore
a,active,True,True,A Fund,closet,0.30,0.01,-0.02,0.35,0.45,600
b,active,True,True,B Fund,closet_underperforming,0.35,-0.01,-0.03,0.35,0.45,300
c,active,True,True,C Fund,truly_active,0.45,0.02,0.01,0.35,0.45,50
d,active,True,False,D Fund,not_classified,,,,,,50
x,index,True,False,X Index,index_fund,,,,,,900
"""
SENS = """threshold,threshold_value,active_share,underperformance,truly_active,closet,closet_underperforming,not_classified
0.4,0.4,active_share_main_mean,regular_excess_24m,1,1,1,1
0.4,0.4,active_share_main_mean,regular_excess_12m,1,0,2,1
"""


def export(tmp_path, dim_fund=DIM_FUND, sens=SENS):
    (tmp_path / "dim_fund.csv").write_text(dim_fund, encoding="utf-8")
    (tmp_path / "sensitivity.csv").write_text(sens, encoding="utf-8")
    (tmp_path / "build_info.csv").write_text(
        "window_start,window_end,holdings_start,navall_snapshot,threshold_main,generated_at\n"
        "2024-09-01,2026-08-31,2025-09-01,2026-09-24,0.4,2026-10-03 18:03\n", encoding="utf-8")
    (tmp_path / "passive_floor.csv").write_text("nifty50_etf_as,index_plus_sleeve_as,month_start\n0.17,0.2,2025-09-01\n",
                                                encoding="utf-8")
    return tmp_path


def test_literals_follow_power_bi_syntax():
    assert pr.lit_raw(True) == {"Literal": {"Value": "true"}}          # bool before int: True is an int in Python
    assert pr.lit_raw(3)["Literal"]["Value"] == "3L" and pr.lit_raw(0.4)["Literal"]["Value"] == "0.4D"
    assert pr.lit_raw("it's")["Literal"]["Value"] == "'it''s'"


def test_filter_in_and_not_in():
    f = pr.filter_in(pr.col("dim_class", "class_label"), ["Index fund", "Excluded"], negate=True)
    cond = f["filter"]["Where"][0]["Condition"]
    assert "Not" in cond and len(cond["Not"]["Expression"]["In"]["Values"]) == 2
    assert f["expression"]["Column"]["Expression"]["SourceRef"] == {"Entity": "dim_class"}
    with pytest.raises(ReportError, match="columns only"):
        pr.filter_in(pr.msr("Fund Count"), [1])


def test_prototype_query_aliases_and_order():
    q = pr.prototype_query([pr.col("dim_fund", "fund_label"), pr.col("dim_date", "date"), pr.msr("X")],
                           order=[(pr.msr("X"), 2)])
    assert [f["Name"] for f in q["From"]] == ["d", "d1", "m"]          # dim_fund and dim_date get different aliases
    assert q["Select"][1]["Column"]["Expression"]["SourceRef"] == {"Source": "d1"}
    assert q["OrderBy"][0]["Direction"] == 2 and q["Select"][2]["Name"] == "_Measures.X"


def test_page_numbers_come_from_the_export(tmp_path):
    n = pr.page_numbers(export(tmp_path))
    assert (n["held"], n["closet"], n["cu"], n["truly"]) == (3, 2, 1, 1)
    assert n["beat24"] == 1 and n["trail12"] == 2 and n["moved12"] == 1   # 12m moves one more fund to underperforming
    assert n["aaum_pct"] == pytest.approx(100 * 950 / 1000)                # index fund excluded from the base
    assert n["default_fund"] == "A Fund" and n["holdings"] == "Sep-2025 to Aug-2026"
    assert (n["band_lo_txt"], n["band_hi_txt"]) == (0.35, 0.45)


def test_page_numbers_stop_on_a_contradictory_export(tmp_path):
    with pytest.raises(ReportError, match="disagrees with threshold_main"):
        pr.page_numbers(export(tmp_path, DIM_FUND.replace("c,active,True,True,C Fund,truly_active,0.45",
                                                          "c,active,True,True,C Fund,truly_active,0.39")))
    with pytest.raises(ReportError, match="sensitivity"):
        pr.page_numbers(export(tmp_path, sens=SENS.replace("regular_excess_24m,1,1,1,1", "regular_excess_24m,2,1,0,1")))


def test_check_catches_unknown_fields_and_bad_layout():
    schemas = {"dim_fund": [("fund_label", "string")]}
    good = ((0, 0, 100, 100), pr.visual("tableEx", {"Values": [pr.col("dim_fund", "fund_label"), pr.msr("A")]}), [])
    pr.check([("p", [good])], schemas, {"A"})
    with pytest.raises(ReportError, match=r"measure \[B\]"):
        pr.check([("p", [((0, 0, 10, 10), pr.card(pr.msr("B"), "t"), [])])], schemas, {"A"})
    with pytest.raises(ReportError, match="dim_fund.nope"):
        pr.check([("p", [((0, 0, 10, 10), pr.visual("tableEx", {"Values": [pr.col("dim_fund", "nope")]}), [])])],
                 schemas, {"A"})
    with pytest.raises(ReportError, match="overlaps"):
        pr.check([("p", [good, ((50, 50, 100, 100), pr.card(pr.msr("A"), "t"), [])])], schemas, {"A"})
    with pytest.raises(ReportError, match="off the canvas"):
        pr.check([("p", [((1200, 0, 100, 10), pr.card(pr.msr("A"), "t"), [])])], schemas, {"A"})


def test_formatting_measures_count_as_used_fields():
    sv = pr.visual("tableEx", {"Values": [pr.msr("E")]}, objects={"values": [pr.fx(pr.msr("E"), pr.msr("E Colour"), "fontColor")]})
    assert pr.Field("_Measures", "E Colour", "Measure") in pr.fields_used(sv)


needs_export = pytest.mark.skipif(not (pbip.POWERBI / "dim_fund.csv").exists(), reason="data/powerbi not built")


@needs_export
def test_full_report_has_five_valid_pages():
    files = pbip.build_files(pbip.POWERBI, pbip.DASHBOARD / "measures.dax", "C:\\data\\powerbi\\")
    r = json.loads(files["closet_indexing.Report/report.json"])
    assert [s["displayName"] for s in r["sections"]] == ["The answer", "Active share vs outcome", "Fund detail",
                                                         "Robustness", "Method and limitations"]
    names = []
    for s in r["sections"]:
        json.loads(s["filters"])
        for v in s["visualContainers"]:
            cfg = json.loads(v["config"])
            json.loads(v["filters"])
            names.append(cfg["name"])
    assert len(names) == len(set(names))
    n = pr.page_numbers(pbip.POWERBI)
    answer = json.dumps(r["sections"][0])
    assert f"{n['beat24']} of these {n['closet']} funds" in answer       # the caveat is written from the data


def test_committed_measures_include_formatting_measures():
    names = [n for n, _ in pbip.parse_measures((pbip.DASHBOARD / "measures.dax").read_text(encoding="utf-8"))]
    assert {"Fund Count", "Variant Class", "Variant Colour", "Excess Regular 24m Colour"} <= set(names)
    assert pbip.measure_format("Variant Class") == "" and pbip.measure_format("Excess Regular 24m Colour") == ""
    assert pbip.measure_format("Fund Count") == "0" and pbip.measure_folder("Variant Colour") == "Formatting"
