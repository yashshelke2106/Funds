"""Scaffold a Power BI Project (.pbip) holding the data model for the dashboard (D-061).

    python -m src.export.pbip            # writes dashboard/closet_indexing.pbip + two folders
    python -m src.export.pbip --force    # overwrite an existing scaffold (this DISCARDS report pages built in it)

Everything in the model comes from files that already exist: column names and types from data/powerbi/*.csv,
measures from dashboard/measures.dax, relationships from the table below (same as dashboard/README.md section 2).
The report itself is one empty page: the visuals are built by hand from the layout spec.
This is a one-time scaffold and is deliberately NOT a pipeline step, because Power BI Desktop rewrites these files
when the report is saved and a rebuild would wipe the pages.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from pathlib import Path

import pandas as pd

from src import config

POWERBI = config.DATA / "powerbi"
DASHBOARD = config.ROOT / "dashboard"
NAME = "closet_indexing"
TABLES = ["dim_fund", "dim_date", "dim_class", "dim_plan", "fact_fund_month", "fact_rolling", "fact_daily",
          "fact_ter_daily", "fact_variant", "sensitivity", "passive_floor", "build_info"]
DATE_COLUMNS = {"date", "month_start", "month_end", "available_from", "window_start", "window_end", "holdings_start",
                "navall_snapshot"}
TEXT_COLUMNS = {"exclusion_reason", "generated_at"}          # may be all-empty or look like something else
# (many side table, column) -> (one side table, column); all many-to-one, single direction
RELATIONSHIPS = [
    ("fact_fund_month", "fund_id", "dim_fund", "fund_id"), ("fact_rolling", "fund_id", "dim_fund", "fund_id"),
    ("fact_daily", "fund_id", "dim_fund", "fund_id"), ("fact_ter_daily", "fund_id", "dim_fund", "fund_id"),
    ("fact_variant", "fund_id", "dim_fund", "fund_id"),
    ("fact_daily", "date", "dim_date", "date"), ("fact_ter_daily", "date", "dim_date", "date"),
    ("fact_rolling", "month_end", "dim_date", "date"), ("fact_fund_month", "month_start", "dim_date", "date"),
    ("passive_floor", "month_start", "dim_date", "date"),
    ("fact_daily", "plan", "dim_plan", "plan"), ("fact_rolling", "plan", "dim_plan", "plan"),
    ("fact_ter_daily", "plan", "dim_plan", "plan"),
    ("dim_fund", "class_main", "dim_class", "class_main"),
]
SORT_BY = {("dim_class", "class_label"): "class_sort", ("dim_date", "month_label"): "month_sort",
           ("dim_plan", "plan_label"): "plan_sort"}
NO_SUMMARY = {"year", "threshold", "threshold_value", "threshold_main", "stable_band_low", "stable_band_high"}
THRESHOLD_MIN, THRESHOLD_MAX = "0.20", "0.70"     # steps of 0.01, as in measures.dax
DAX_KEYWORDS = {"VAR", "RETURN", "CALCULATE", "COUNTROWS", "DIVIDE", "IF", "SWITCH", "FILTER", "AVERAGE", "SUM"}
M_TYPE = {"string": "type text", "int64": "Int64.Type", "double": "type number", "boolean": "type logical", "dateTime": "type date"}


class PbipError(Exception):
    pass


# ---------- measures

def parse_measures(text: str) -> list[tuple[str, str]]:
    """(name, DAX) pairs from measures.dax. A measure starts at column 0 with 'Name =', runs to the next blank
    line, comment or measure; comment lines are dropped."""
    out: list[tuple[str, list[str]]] = []
    current = None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("//"):
            current = None
            continue
        m = re.match(r"^([A-Za-z][^=\[]*?) =(?: (.*))?$", line)
        if m and m.group(1).split()[0] not in DAX_KEYWORDS:
            current = (m.group(1).strip(), [m.group(2)] if m.group(2) else [])
            out.append(current)
        elif current is None:
            raise PbipError(f"measures.dax: line belongs to no measure: {line!r}")
        else:
            current[1].append(line.rstrip())
    measures = [(n, "\n".join(b)) for n, b in out]
    names = [n for n, _ in measures]
    if len(set(names)) != len(names):
        raise PbipError(f"measures.dax: duplicate measure names {sorted({n for n in names if names.count(n) > 1})}")
    empty = [n for n, b in measures if not b.strip()]
    if empty:
        raise PbipError(f"measures.dax: measures with no expression {empty}")
    return measures


def measure_format(name: str) -> str:
    """Format string from the units stated at the top of measures.dax."""
    if name == "Class at Threshold":
        return ""
    if name == "Threshold Value":
        return "0.00"
    if "Rs cr" in name or "Rs 1 lakh" in name:
        return "#,0"
    if " pp" in name:
        return "0.00"
    if "Growth of 100" in name:
        return "0.0"
    if name.endswith("Funds") or name.startswith("Funds") or name.endswith("at Threshold"):
        return "0"
    if name in {"Main Label Agreement", "Variant Agreement %"}:
        return "0%"
    if any(k in name for k in ("Excess", "Alpha", "Tracking", "Turnover")):
        return "0.00%"
    return "0.0%"


def measure_folder(name: str) -> str:
    if "at Threshold" in name or name in {"Threshold Value", "Variant Agreement %", "Main Label Agreement"}:
        return "Robustness"
    if name.endswith("Funds") or name.startswith("Funds"):
        return "Counts"
    if "Fee" in name or "TER" in name or "AUM" in name:
        return "Fees"
    if "Growth" in name or "Rolling" in name or "(month)" in name:
        return "Time series"
    if "Passive" in name or "Nifty" in name:
        return "Passive floors"
    return "Fund metrics"


# ---------- TMDL

def quote(name: str) -> str:
    """Every object name is quoted, so a column called date, window or format can never be read as a keyword."""
    return "'" + name.replace("'", "''") + "'"


def column_type(name: str, dtype: str) -> str:
    if name in DATE_COLUMNS:
        return "dateTime"
    if name in TEXT_COLUMNS:
        return "string"
    if dtype == "bool":
        return "boolean"
    if dtype.startswith("int"):
        return "int64"
    if dtype.startswith("float"):
        return "double"
    return "string"


def table_schema(csv: Path) -> list[tuple[str, str]]:
    d = pd.read_csv(csv)
    return [(c, column_type(c, str(t))) for c, t in d.dtypes.items()]


def table_tmdl(table: str, schema: list[tuple[str, str]]) -> str:
    key_of_facts = {"fund_id", "plan"} if table.startswith("fact_") else set()
    lines = [f"table {quote(table)}"]
    if table == "dim_date":
        lines.append("\tdataCategory: Time")
    lines.append("")
    for col, typ in schema:
        lines.append(f"\tcolumn {quote(col)}")
        lines.append(f"\t\tdataType: {typ}")
        if table == "dim_date" and col == "date":
            lines.append("\t\tisKey")
        if col.endswith("_sort") or col in key_of_facts:
            lines.append("\t\tisHidden")
        if typ == "dateTime":
            lines.append("\t\tformatString: yyyy-mm-dd")
        numeric = typ in {"int64", "double"}
        summarise = "sum" if numeric and not col.endswith("_sort") and col not in NO_SUMMARY else "none"
        lines.append(f"\t\tsummarizeBy: {summarise}")
        lines.append(f"\t\tsourceColumn: {col}")
        if (table, col) in SORT_BY:
            lines.append(f"\t\tsortByColumn: {quote(SORT_BY[(table, col)])}")
        if typ == "dateTime":
            lines += ["", "\t\tannotation UnderlyingDateTimeDataType = Date"]
        lines.append("")
    types = ", ".join('{"%s", %s}' % (c, M_TYPE[t]) for c, t in schema)
    lines += [f"\tpartition {quote(table)} = m", "\t\tmode: import", "\t\tsource =",
              "\t\t\t\tlet", f'\t\t\t\t    Source = fnLoad("{table}"),',
              f'\t\t\t\t    Typed = Table.TransformColumnTypes(Source, {{{types}}}, "en-US")',
              "\t\t\t\tin", "\t\t\t\t    Typed", ""]
    return "\n".join(lines)


def measures_tmdl(measures: list[tuple[str, str]]) -> str:
    lines = [f"table {quote('_Measures')}", ""]
    for name, dax in measures:
        body = dax.splitlines()
        if len(body) == 1:
            lines.append(f"\tmeasure {quote(name)} = {body[0].strip()}")
        else:
            lines.append(f"\tmeasure {quote(name)} =")
            lines += ["\t\t\t" + b for b in body]
        if measure_format(name):
            lines.append(f"\t\tformatString: {measure_format(name)}")
        lines += [f"\t\tdisplayFolder: {measure_folder(name)}", ""]
    lines += [f"\tcolumn {quote('Placeholder')}", "\t\tdataType: string", "\t\tisHidden", "\t\tsummarizeBy: none",
              "\t\tsourceColumn: Placeholder", "",
              f"\tpartition {quote('_Measures')} = m", "\t\tmode: import", "\t\tsource =",
              "\t\t\t\tlet", "\t\t\t\t    Source = #table(type table [Placeholder = text], {})",
              "\t\t\t\tin", "\t\t\t\t    Source", ""]
    return "\n".join(lines)


def threshold_tmdl() -> str:
    """The slider table. An ordinary query, not a DAX calculated table: whole numbers divided by 100 give exact
    steps (0.40 is 0.40), and the file needs no calculated-table metadata."""
    lo, hi = round(float(THRESHOLD_MIN) * 100), round(float(THRESHOLD_MAX) * 100)
    return "\n".join([
        f"table {quote('Threshold')}", "",
        f"\tcolumn {quote('Threshold')}", "\t\tdataType: double", "\t\tformatString: 0.00", "\t\tsummarizeBy: none",
        "\t\tsourceColumn: Threshold", "",
        f"\tpartition {quote('Threshold')} = m", "\t\tmode: import", "\t\tsource =",
        "\t\t\t\tlet",
        f"\t\t\t\t    Steps = List.Transform({{{lo}..{hi}}}, each _ / 100),",
        "\t\t\t\t    Source = Table.FromList(Steps, Splitter.SplitByNothing(), {\"Threshold\"}),",
        "\t\t\t\t    Typed = Table.TransformColumnTypes(Source, {{\"Threshold\", type number}})",
        "\t\t\t\tin", "\t\t\t\t    Typed", ""])


def relationships_tmdl(schemas: dict[str, list[tuple[str, str]]]) -> str:
    lines = []
    for ft, fc, tt, tc in RELATIONSHIPS:
        for t, c in ((ft, fc), (tt, tc)):
            if c not in dict(schemas[t]):
                raise PbipError(f"relationship column {t}[{c}] is not in data/powerbi/{t}.csv")
        if dict(schemas[ft])[fc] != dict(schemas[tt])[tc]:
            raise PbipError(f"relationship {ft}[{fc}] -> {tt}[{tc}] joins different data types")
        lines += [f"relationship {quote(f'{ft}_{fc}__{tt}')}", f"\tfromColumn: {quote(ft)}.{quote(fc)}", f"\ttoColumn: {quote(tt)}.{quote(tc)}", ""]
    return "\n".join(lines)


def expressions_tmdl(data_folder: str) -> str:
    return "\n".join([
        f'expression DataFolder = "{data_folder}" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]',
        "", "\tannotation PBI_ResultType = Text", "",
        "expression fnLoad =",
        "\t\t(name as text) =>",
        "\t\tlet",
        '\t\t    Source = Csv.Document(File.Contents(DataFolder & name & ".csv"), [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),',
        "\t\t    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true])",
        "\t\tin",
        "\t\t    Promoted",
        "", "\tannotation PBI_ResultType = Function", ""])


def model_tmdl(tables: list[str]) -> str:
    order = json.dumps(["DataFolder", "fnLoad"] + tables)
    return "\n".join(["model Model", "\tculture: en-US", "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
                      "\tsourceQueryCulture: en-US", "\tdataAccessOptions", "\t\tlegacyRedirects",
                      "\t\treturnErrorValuesAsNull", "",
                      "annotation __PBI_TimeIntelligenceEnabled = 0", "", f"annotation PBI_QueryOrder = {order}", ""]
                     + [f"ref table {quote(t)}" for t in tables] + [""])


def platform(kind: str) -> str:
    return json.dumps({"$schema": "https://developer.microsoft.com/json-schemas/fabric/gitIntegration/platformProperties/2.0.0/schema.json",
                       "metadata": {"type": kind, "displayName": NAME},
                       "config": {"version": "2.0", "logicalId": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{NAME}/{kind}"))}}, indent=2)


def build_files(powerbi: Path, measures_file: Path, data_folder: str) -> dict[str, str]:
    """Relative path -> file text for the whole project."""
    missing = [t for t in TABLES if not (powerbi / f"{t}.csv").exists()]
    if missing:
        raise PbipError(f"missing {missing} in {powerbi}; run `python run_pipeline.py export --offline` first")
    if not data_folder.endswith(("\\", "/")):
        raise PbipError("the data folder must end with a path separator")
    schemas = {t: table_schema(powerbi / f"{t}.csv") for t in TABLES}
    measures = parse_measures(measures_file.read_text(encoding="utf-8"))
    referenced = {(t, c) for _, dax in measures for t, c in re.findall(r"\b([a-z_]+)\[([a-z0-9_]+)\]", dax)}
    unknown = sorted((t, c) for t, c in referenced if t not in schemas or c not in dict(schemas[t]))
    if unknown:
        raise PbipError(f"measures.dax refers to columns the export does not have: {unknown}")
    sm, rp = f"{NAME}.SemanticModel", f"{NAME}.Report"
    tables = TABLES + ["Threshold", "_Measures"]
    files = {
        f"{NAME}.pbip": json.dumps({"version": "1.0", "artifacts": [{"report": {"path": rp}}], "settings": {"enableAutoRecovery": True}}, indent=2),
        ".gitignore": "**/.pbi/localSettings.json\n**/.pbi/cache.abf\n",
        f"{sm}/definition.pbism": json.dumps({"version": "4.0", "settings": {}}, indent=2),
        f"{sm}/.platform": platform("SemanticModel"),
        f"{sm}/definition/database.tmdl": "database\n\tcompatibilityLevel: 1567\n",
        f"{sm}/definition/model.tmdl": model_tmdl(tables),
        f"{sm}/definition/expressions.tmdl": expressions_tmdl(data_folder),
        f"{sm}/definition/relationships.tmdl": relationships_tmdl(schemas),
        f"{sm}/definition/tables/Threshold.tmdl": threshold_tmdl(),
        f"{sm}/definition/tables/_Measures.tmdl": measures_tmdl(measures),
        f"{rp}/definition.pbir": json.dumps({"version": "1.0", "datasetReference": {"byPath": {"path": f"../{sm}"}}}, indent=2),
        f"{rp}/.platform": platform("Report"),
        f"{rp}/report.json": json.dumps({
            "config": json.dumps({"version": "5.37", "themeCollection": {}, "activeSectionIndex": 0}),
            "layoutOptimization": 0, "resourcePackages": [],
            "sections": [{"name": "ReportSection1", "displayName": "The answer", "displayOption": 1, "width": 1280,
                          "height": 720, "config": "{}", "filters": "[]", "visualContainers": []}]}, indent=2),
    }
    for t in TABLES:
        files[f"{sm}/definition/tables/{t}.tmdl"] = table_tmdl(t, schemas[t])
    return files


def run(out: Path = DASHBOARD, powerbi: Path = POWERBI, measures_file: Path = DASHBOARD / "measures.dax",
        data_folder: str | None = None, force: bool = False) -> list[Path]:
    data_folder = str(powerbi.resolve()) + "\\" if data_folder is None else data_folder
    files = build_files(powerbi, measures_file, data_folder)
    if (out / f"{NAME}.pbip").exists() and not force:
        raise PbipError(f"{out / (NAME + '.pbip')} already exists. Re-running would discard any report pages built in it; "
                        f"pass --force only if that is what you want.")
    written = []
    for rel, text in files.items():
        p = out / rel
        if rel == ".gitignore" and p.exists():
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8", newline="\n")
        written.append(p)
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true", help="overwrite an existing scaffold (discards report pages)")
    ap.add_argument("--data-folder", help="value for the DataFolder parameter; default: this repo's data\\powerbi\\")
    a = ap.parse_args()
    try:
        written = run(data_folder=a.data_folder, force=a.force)
    except PbipError as e:
        print(e)
        return 1
    print(f"wrote {len(written)} files; open {DASHBOARD / (NAME + '.pbip')} in Power BI Desktop")
    return 0


if __name__ == "__main__":
    sys.exit(main())
