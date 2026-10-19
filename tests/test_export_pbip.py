"""Power BI Project scaffold (D-061): measure parsing and TMDL text on small invented inputs (format checks, not
data), and the guards that stop a wrong or destructive scaffold."""
import json

import pytest

from src.export import pbip
from src.export.pbip import PbipError

DAX = """// header comment
// another
One Line = SUM ( t[a] )
Two Lines =
CALCULATE ( SUM ( t[a] ), t[b] = TRUE () )

// comment directly above
With Vars =
VAR x = SUM ( t[a] )
RETURN
    DIVIDE ( x, 2 )
Name (Rs cr), odd = AVERAGE ( t[a] )
"""


def test_parse_measures_splits_on_names_not_on_equals_signs_inside_dax():
    m = dict(pbip.parse_measures(DAX))
    assert list(m) == ["One Line", "Two Lines", "With Vars", "Name (Rs cr), odd"]
    assert m["One Line"] == "SUM ( t[a] )"
    assert m["Two Lines"] == "CALCULATE ( SUM ( t[a] ), t[b] = TRUE () )"      # the '= TRUE' is not a new measure
    assert m["With Vars"].splitlines() == ["VAR x = SUM ( t[a] )", "RETURN", "    DIVIDE ( x, 2 )"]


def test_parse_measures_rejects_duplicates_orphans_and_empty():
    with pytest.raises(PbipError, match="duplicate"):
        pbip.parse_measures("A = 1\nA = 2\n")
    with pytest.raises(PbipError, match="no measure"):
        pbip.parse_measures("    DIVIDE ( 1, 2 )\n")
    with pytest.raises(PbipError, match="no expression"):
        pbip.parse_measures("A =\n\nB = 1\n")


def test_committed_measures_file_parses():
    names = [n for n, _ in pbip.parse_measures((pbip.DASHBOARD / "measures.dax").read_text(encoding="utf-8"))]
    assert len(names) == 41 and names[0] == "Threshold Value" and "Annual Fee Gap Closet (Rs cr)" in names


def test_measure_formats_follow_the_units():
    assert pbip.measure_format("Fee Gap pp (avg)") == "0.00"                  # already percentage points
    assert pbip.measure_format("Active Share (12m avg)") == "0.0%"            # fraction
    assert pbip.measure_format("Excess Regular 24m") == "0.00%"
    assert pbip.measure_format("Annual Fee Gap Closet (Rs cr)") == "#,0"
    assert pbip.measure_format("Closet at Threshold") == "0" and pbip.measure_format("Class at Threshold") == ""


def test_column_types_and_quoting():
    assert pbip.column_type("month_end", "object") == "dateTime" and pbip.column_type("fund_id", "object") == "string"
    assert pbip.column_type("exclusion_reason", "float64") == "string"         # an all-empty text column
    assert pbip.column_type("n_obs", "int64") == "int64" and pbip.column_type("has_holdings", "bool") == "boolean"
    assert pbip.quote("date") == "'date'" and pbip.quote("it's") == "'it''s'"


def test_table_tmdl_types_sorting_and_hidden_keys(tmp_path):
    (tmp_path / "dim_plan.csv").write_text("plan,plan_label,plan_sort\nregular,Regular plan,1\n", encoding="utf-8")
    text = pbip.table_tmdl("dim_plan", pbip.table_schema(tmp_path / "dim_plan.csv"))
    assert "\tcolumn 'plan_label'\n\t\tdataType: string\n\t\tsummarizeBy: none\n\t\tsourceColumn: plan_label\n\t\tsortByColumn: 'plan_sort'" in text
    assert "\tcolumn 'plan_sort'\n\t\tdataType: int64\n\t\tisHidden\n\t\tsummarizeBy: none" in text
    assert '{"plan", type text}, {"plan_label", type text}, {"plan_sort", Int64.Type}' in text
    assert 'Source = fnLoad("dim_plan")' in text


def test_fact_keys_hidden_and_dates_typed(tmp_path):
    (tmp_path / "fact_daily.csv").write_text("fund_id,plan,date,fund_ret\nf,direct,2026-01-02,0.1\n", encoding="utf-8")
    text = pbip.table_tmdl("fact_daily", pbip.table_schema(tmp_path / "fact_daily.csv"))
    assert "\tcolumn 'fund_id'\n\t\tdataType: string\n\t\tisHidden" in text
    assert "\tcolumn 'date'\n\t\tdataType: dateTime\n\t\tformatString: yyyy-mm-dd" in text and '{"date", type date}' in text
    assert "\tcolumn 'fund_ret'\n\t\tdataType: double\n\t\tsummarizeBy: sum" in text


def test_date_table_is_marked():
    text = pbip.table_tmdl("dim_date", [("date", "dateTime"), ("year", "int64")])
    assert text.startswith("table 'dim_date'\n\tdataCategory: Time") and "\t\tdataType: dateTime\n\t\tisKey" in text


def test_threshold_steps_are_exact():
    assert "List.Transform({20..70}, each _ / 100)" in pbip.threshold_tmdl()


def test_relationships_stop_on_missing_column_or_type_mismatch():
    full = {t: [("fund_id", "string"), ("date", "dateTime"), ("month_end", "dateTime"), ("month_start", "dateTime"),
                ("plan", "string"), ("class_main", "string")] for t in pbip.TABLES}
    assert pbip.relationships_tmdl(full).count("relationship ") == len(pbip.RELATIONSHIPS) == 14
    broken = dict(full, fact_daily=[("fund_id", "string"), ("plan", "string")])
    with pytest.raises(PbipError, match=r"fact_daily\[date\]"):
        pbip.relationships_tmdl(broken)
    mismatch = dict(full, dim_date=[("date", "string")])
    with pytest.raises(PbipError, match="different data types"):
        pbip.relationships_tmdl(mismatch)


needs_export = pytest.mark.skipif(not (pbip.POWERBI / "dim_fund.csv").exists(), reason="data/powerbi not built")


@needs_export
def test_full_scaffold_is_consistent(tmp_path):
    files = pbip.build_files(pbip.POWERBI, pbip.DASHBOARD / "measures.dax", "C:\\data\\powerbi\\")
    sm = "closet_indexing.SemanticModel/definition/"
    assert {f"{sm}tables/{t}.tmdl" for t in pbip.TABLES + ["Threshold", "_Measures"]} <= set(files)
    assert files[sm + "tables/_Measures.tmdl"].count("\tmeasure ") == 41
    assert 'expression DataFolder = "C:\\data\\powerbi\\" meta' in files[sm + "expressions.tmdl"]
    for name in ("closet_indexing.pbip", "closet_indexing.Report/definition.pbir", "closet_indexing.Report/report.json",
                 "closet_indexing.SemanticModel/definition.pbism"):
        json.loads(files[name])                                                 # valid JSON
    assert json.loads(files["closet_indexing.Report/definition.pbir"])["datasetReference"]["byPath"]["path"] == "../closet_indexing.SemanticModel"


@needs_export
def test_run_refuses_to_overwrite_a_built_report(tmp_path):
    pbip.run(out=tmp_path, data_folder="C:\\x\\")
    with pytest.raises(PbipError, match="already exists"):
        pbip.run(out=tmp_path, data_folder="C:\\x\\")
    assert len(pbip.run(out=tmp_path, data_folder="C:\\x\\", force=True)) > 20


@needs_export
def test_data_folder_needs_trailing_separator():
    with pytest.raises(PbipError, match="path separator"):
        pbip.build_files(pbip.POWERBI, pbip.DASHBOARD / "measures.dax", "C:\\data\\powerbi")


def test_rebuild_keeps_the_data_folder(tmp_path):
    sm = tmp_path / "closet_indexing.SemanticModel" / "definition"
    sm.mkdir(parents=True)
    (sm / "expressions.tmdl").write_text('expression DataFolder = "D:\\\\mine\\\\" meta [IsParameterQuery=true]\n',
                                         encoding="utf-8")
    assert pbip.current_data_folder(tmp_path) == "D:\\\\mine\\\\"
    assert pbip.current_data_folder(tmp_path / "nothing") is None


def test_refuses_when_desktop_saved_pbir_folder(tmp_path):
    (tmp_path / f"{pbip.NAME}.Report" / "definition" / "pages").mkdir(parents=True)
    with pytest.raises(pbip.PbipError, match="PBIR"):
        pbip.run(out=tmp_path, force=True)
