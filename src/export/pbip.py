"""Build the Power BI Project (.pbip): data model (D-061) and report pages (D-063).

    python -m src.export.pbip            # writes dashboard/closet_indexing.pbip + two folders
    python -m src.export.pbip --force    # overwrite an existing project
    python run_pipeline.py export        # does the same as part of the pipeline (always overwrites)

Everything comes from files that already exist: column names and types from data/powerbi/*.csv, measures from
dashboard/measures.dax, relationships from the table below (same as dashboard/README.md section 2), and the five
report pages from src/export/pbip_report.py. Since the pages are generated too, rebuilding loses nothing: change the
generator, not the pages in Power BI Desktop. The DataFolder parameter keeps its current value on a rebuild, so the
project can be rebuilt from any machine without pointing Power BI at the wrong folder.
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
from src.export import pbip_report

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
PBIP_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/pbip/pbipProperties/1.0.0/schema.json"
PBIR_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/2.0.0/schema.json"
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
    if name in {"Class at Threshold", "Variant Class"} or "Colour" in name:
        return ""
    if name == "Fund Count":
        return "0"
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
    if "Colour" in name or name == "Variant Class":
        return "Formatting"
    if name == "Fund Count":
        return "Counts"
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
        f"{NAME}.pbip": json.dumps({"$schema": PBIP_SCHEMA, "version": "1.0", "artifacts": [{"report": {"path": rp}}], "settings": {"enableAutoRecovery": True}}, indent=2),
        ".gitignore": "**/.pbi/localSettings.json\n**/.pbi/cache.abf\n",
        f"{sm}/definition.pbism": json.dumps({"version": "4.0", "settings": {}}, indent=2),
        f"{sm}/.platform": platform("SemanticModel"),
        f"{sm}/definition/database.tmdl": "database\n\tcompatibilityLevel: 1606\n",
        f"{sm}/definition/model.tmdl": model_tmdl(tables),
        f"{sm}/definition/expressions.tmdl": expressions_tmdl(data_folder),
        f"{sm}/definition/relationships.tmdl": relationships_tmdl(schemas),
        f"{sm}/definition/tables/Threshold.tmdl": threshold_tmdl(),
        f"{sm}/definition/tables/_Measures.tmdl": measures_tmdl(measures),
        f"{rp}/definition.pbir": json.dumps({"$schema": PBIR_SCHEMA, "version": "4.0", "datasetReference": {"byPath": {"path": f"../{sm}"}}}, indent=2),
        f"{rp}/.platform": platform("Report"),
        f"{rp}/report.json": pbip_report.report_json(powerbi, {**schemas, "Threshold": [("Threshold", "double")]},
                                                            {n for n, _ in measures}),
    }
    for t in TABLES:
        files[f"{sm}/definition/tables/{t}.tmdl"] = table_tmdl(t, schemas[t])
    return files


def current_data_folder(out: Path) -> str | None:
    """The DataFolder value in an existing project, if there is one."""
    p = out / f"{NAME}.SemanticModel" / "definition" / "expressions.tmdl"
    if not p.exists():
        return None
    m = re.search(r'^expression DataFolder = "([^"]*)"', p.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def run(out: Path = DASHBOARD, powerbi: Path = POWERBI, measures_file: Path = DASHBOARD / "measures.dax",
        data_folder: str | None = None, force: bool = False) -> list[Path]:
    if data_folder is None:
        data_folder = current_data_folder(out) or str(powerbi.resolve()) + "\\"
    pbir = out / f"{NAME}.Report" / "definition"
    if pbir.is_dir():
        # Desktop converts report.json to this folder format when it saves; with both present the report is
        # ambiguous, and --force would not remove the folder (D-065).
        raise PbipError(f"{pbir} exists: Power BI Desktop has saved the report in its folder (PBIR) format. "
                        f"The pages are generated into report.json, so move that save out of the way first, "
                        f"e.g. git stash push -u -- dashboard (D-065).")
    files = build_files(powerbi, measures_file, data_folder)
    if (out / f"{NAME}.pbip").exists() and not force:
        raise PbipError(f"{out / (NAME + '.pbip')} already exists. Re-running replaces the model and the pages "
                        f"(anything edited by hand in Power BI Desktop is lost); pass --force to do it.")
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
    ap.add_argument("--force", action="store_true", help="overwrite an existing project (discards hand edits)")
    ap.add_argument("--data-folder", help="value for the DataFolder parameter; default: keep the current value, "
                                          "else this repo's data\\powerbi\\")
    a = ap.parse_args()
    try:
        written = run(data_folder=a.data_folder, force=a.force)
    except (PbipError, pbip_report.ReportError) as e:
        print(e)
        return 1
    print(f"wrote {len(written)} files; open {DASHBOARD / (NAME + '.pbip')} in Power BI Desktop")
    return 0


if __name__ == "__main__":
    sys.exit(main())
