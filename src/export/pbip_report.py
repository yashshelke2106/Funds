"""The five report pages of the Power BI Project, generated (D-063).

The layout follows dashboard/README.md section 4. Every number written on a page (counts, the threshold, the stable
band, coverage) is read from data/powerbi/*.csv here, never typed in, so the pages cannot drift from the pipeline.
Edit this file, not the pages in Power BI Desktop: `python run_pipeline.py export` rewrites report.json.

The file format is Power BI's report.json (legacy, non-PBIR): each visual is a JSON string holding a query
(`prototypeQuery`), the fields per visual role (`projections`) and formatting (`objects`, `vcObjects`).
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

W, H = 1280, 720                                   # 16:9 canvas
CLASS_COLOURS = {"Truly active": "#2E6DB4", "Closet indexer": "#D99A00", "Closet + underperforming": "#C0392B",
                 "Not classified": "#9AA0A6", "Index fund": "#5B5B5B", "Excluded": "#CFCFCF"}
GREY = "#5B5B5B"
CLOSET = ["closet", "closet_underperforming"]


class ReportError(Exception):
    pass


# ---------- fields and literals

@dataclass(frozen=True)
class Field:
    entity: str
    prop: str
    kind: str = "Column"                           # Column | Measure

    @property
    def ref(self) -> str:
        return f"{self.entity}.{self.prop}"


def col(entity: str, prop: str) -> Field:
    return Field(entity, prop)


def msr(prop: str) -> Field:
    return Field("_Measures", prop, "Measure")


def _literal_text(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return f"{v}L"
    if isinstance(v, float):
        return f"{v!r}D"
    return "'" + str(v).replace("'", "''") + "'"


def lit_raw(v) -> dict:
    return {"Literal": {"Value": _literal_text(v)}}


def lit(v) -> dict:
    return {"expr": lit_raw(v)}


def _expr(f: Field, source: dict) -> dict:
    return {f.kind: {"Expression": {"SourceRef": source}, "Property": f.prop}}


def _id(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, default=str).encode()).hexdigest()[:20]


def _aliases(entities: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for e in entities:
        base = e.strip("_")[0].lower()
        a, i = base, 1
        while a in out.values():
            a, i = f"{base}{i}", i + 1
        out[e] = a
    return out


def prototype_query(fields: list[Field], order: list[tuple[Field, int]] | None = None) -> dict:
    """Direction 1 = ascending, 2 = descending."""
    entities = list(dict.fromkeys(f.entity for f in fields + [o for o, _ in order or []]))
    al = _aliases(entities)
    q = {"Version": 2,
         "From": [{"Name": al[e], "Entity": e, "Type": 0} for e in entities],
         "Select": [{**_expr(f, {"Source": al[f.entity]}), "Name": f.ref, "NativeReferenceName": f.prop}
                    for f in fields]}
    if order:
        q["OrderBy"] = [{"Direction": d, "Expression": _expr(f, {"Source": al[f.entity]})} for f, d in order]
    return q


def where_in(f: Field, values: list, negate: bool = False) -> dict:
    if f.kind != "Column":
        raise ReportError(f"filters are on columns only, not {f.ref}")
    cond = {"In": {"Expressions": [_expr(f, {"Source": "t"})], "Values": [[lit_raw(v)] for v in values]}}
    if negate:
        cond = {"Not": {"Expression": cond}}
    return {"Version": 2, "From": [{"Name": "t", "Entity": f.entity, "Type": 0}], "Where": [{"Condition": cond}]}


def filter_in(f: Field, values: list, negate: bool = False) -> dict:
    """A visual- or page-level filter: f in values (or not in)."""
    return {"name": _id("filter", f.ref, values, negate), "expression": _expr(f, {"Entity": f.entity}),
            "filter": where_in(f, values, negate), "type": "Categorical", "howCreated": 1}


# ---------- visuals

def visual(vtype: str, roles: dict[str, list[Field]], title: str | None = None,
           order: list[tuple[Field, int]] | None = None, objects: dict | None = None,
           names: dict[Field, str] | None = None) -> dict:
    fields = list(dict.fromkeys(f for fs in roles.values() for f in fs))
    sv = {"visualType": vtype,
          "projections": {r: [{"queryRef": f.ref, **({"active": True} if r == "Category" else {})} for f in fs]
                          for r, fs in roles.items()},
          "prototypeQuery": prototype_query(fields, order)}
    if names:
        sv["columnProperties"] = {f.ref: {"displayName": n} for f, n in names.items()}
    if objects:
        sv["objects"] = objects
    if title:
        sv["vcObjects"] = {"title": [{"properties": {"show": lit(True), "text": lit(title)}}]}
    return sv


def card(m: Field, title: str) -> dict:
    return visual("card", {"Values": [m]}, title=title,
                  objects={"categoryLabels": [{"properties": {"show": lit(False)}}]})


def textbox(paragraphs: list[tuple[str, int, bool]]) -> dict:
    """paragraphs: (text, font size in pt, bold)."""
    return {"visualType": "textbox", "objects": {"general": [{"properties": {"paragraphs": [
        {"textRuns": [{"value": t, "textStyle": {"fontSize": f"{size}pt", **({"fontWeight": "bold"} if bold else {})}}]}
        for t, size, bold in paragraphs]}}]}}


def colour_by_value(f: Field, colours: dict[str, str]) -> list[dict]:
    return [{"properties": {"fill": {"solid": {"color": lit(hexcode)}}},
             "selector": {"data": [{"scopeId": {"Comparison": {"ComparisonKind": 0,
                                                                "Left": _expr(f, {"Entity": f.entity}),
                                                                "Right": lit_raw(value)}}}]}}
            for value, hexcode in colours.items()]


def fx(target: Field, colour: Field, prop: str) -> dict:
    """Field-value conditional formatting: `prop` of the cells of `target` takes the colour the measure returns."""
    return {"properties": {prop: {"solid": {"color": {"expr": _expr(colour, {"Entity": colour.entity})}}}},
            "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": target.ref}}


def ref_line(value: float, label: str, colour: str = GREY, n: int = 1) -> dict:
    return {"properties": {"show": lit(True), "displayName": lit(label), "value": lit(float(value)),
                           "lineColor": {"solid": {"color": lit(colour)}}, "style": lit("dashed"),
                           "dataLabelShow": lit(True)},
            "selector": {"id": str(n)}}


def slicer(f: Field, mode: str, default=None, label: str | None = None) -> dict:
    objects = {"data": [{"properties": {"mode": lit(mode)}}],
               "selection": [{"properties": {"singleSelect": lit(True), "strictSingleSelect": lit(True)}}]}
    if default is not None:
        objects["general"] = [{"properties": {"filter": {"filter": where_in(f, [default])}}}]
    return visual("slicer", {"Values": [f]}, objects=objects, names={f: label} if label else None)


# ---------- numbers written on the pages

def _month(d: str) -> str:
    return pd.Timestamp(d).strftime("%b-%Y")


def page_numbers(powerbi: Path) -> dict:
    """Everything a page states, from the export. Stops if the export contradicts itself."""
    f = pd.read_csv(powerbi / "dim_fund.csv")
    b = pd.read_csv(powerbi / "build_info.csv").iloc[0]
    s = pd.read_csv(powerbi / "sensitivity.csv")
    pf = pd.read_csv(powerbi / "passive_floor.csv")
    held = f[f["has_holdings"].astype(bool)]
    t = float(b["threshold_main"])
    counts = held["class_main"].value_counts()
    n_truly, n_closet, n_cu = (int(counts.get(c, 0)) for c in ("truly_active", "closet", "closet_underperforming"))
    if n_truly + n_closet + n_cu != len(held):
        raise ReportError(f"class_main does not cover the {len(held)} funds with holdings: {counts.to_dict()}")
    a = held["active_share_main_mean"]
    closet_mask = held["class_main"].isin(CLOSET)
    if (a[closet_mask] >= t).any() or (a[~closet_mask] < t).any():
        raise ReportError(f"class_main disagrees with threshold_main = {t}")
    lo, hi = float(held["stable_band_low"].iloc[0]), float(held["stable_band_high"].iloc[0])
    if not lo < t <= hi:
        raise ReportError(f"threshold {t} is outside its own stable band ({lo}, {hi}]")
    closet = held[closet_mask]

    def sens(under: str) -> pd.Series:
        r = s[(s["threshold_value"].round(4) == round(t, 4)) & (s["active_share"] == "active_share_main_mean")
              & (s["underperformance"] == under)]
        if len(r) != 1:
            raise ReportError(f"sensitivity has {len(r)} rows for threshold {t}, {under}")
        return r.iloc[0]

    s24, s12 = sens("regular_excess_24m"), sens("regular_excess_12m")
    if (int(s24["closet"]), int(s24["closet_underperforming"]), int(s24["truly_active"])) != (n_closet, n_cu, n_truly):
        raise ReportError("sensitivity (main, 24m) disagrees with class_main")
    eligible = f[(f["role"] == "active") & f["eligible"].astype(bool)]
    largest = closet.sort_values("regular_aaum_crore", ascending=False)
    return {
        "t": t, "held": len(held), "truly": n_truly, "closet_only": n_closet, "cu": n_cu, "closet": len(closet),
        "beat24": int((closet["excess_regular_24m"] >= 0).sum()),
        "trail12": int((closet["excess_regular_12m"] < 0).sum()),
        "moved12": int(s12["closet_underperforming"]) - int(s24["closet_underperforming"]),
        "band_lo": lo, "band_hi": hi,
        "band_lo_txt": math.ceil(lo * 100) / 100, "band_hi_txt": math.floor(hi * 100) / 100,
        "eligible": len(eligible),
        "aaum_pct": 100 * held["regular_aaum_crore"].sum() / eligible["regular_aaum_crore"].sum(),
        "floor": float(pf["index_plus_sleeve_as"].mean()),
        "window": f"{_month(b['window_start'])} to {_month(b['window_end'])}",
        "holdings": f"{_month(b['holdings_start'])} to {_month(b['window_end'])}",
        "default_fund": str(largest["fund_label"].iloc[0]),
    }


# ---------- pages

Box = tuple[int, int, int, int]                   # x, y, width, height


def title_box(title: str, subtitle: str) -> tuple[Box, dict, list]:
    return (16, 8, W - 32, 56), textbox([(title, 18, True), (subtitle, 10, False)]), []


def page_answer(n: dict) -> tuple[str, list]:
    cls_label, fund_label = col("dim_class", "class_label"), col("dim_fund", "fund_label")
    class_main = col("dim_fund", "class_main")
    e24, e12 = msr("Excess Regular 24m"), msr("Excess Regular 12m")
    table_fields = [fund_label, msr("Active Share (12m avg)"), msr("Fee Gap pp (avg)"), e24, e12,
                    msr("Annual Fee Gap (Rs cr)"), msr("Main Label Agreement")]
    cards = [("Funds Classified", "Funds classified"), ("Closet Funds", "Closet indexers"),
             ("Closet Underperforming Funds", "Closet + underperforming"),
             ("Annual Fee Gap Closet (Rs cr)", "Fees paid above an index fund, Rs cr/yr")]
    v = [title_box("How many large-cap funds are closet indexers, and what does it cost?",
                   f"{n['held']} funds with holdings in scope ({n['aaum_pct']:.1f}% of category regular-plan assets). "
                   f"Holdings {n['holdings']}; returns and fees {n['window']}.")]
    for i, (m, t) in enumerate(cards):
        v.append(((16 + i * 316, 72, 300, 110), card(msr(m), t), []))
    v.append(((16, 196, 400, 330),
              visual("clusteredBarChart", {"Category": [cls_label], "Y": [msr("Fund Count")]}, title="Funds by class",
                     objects={"labels": [{"properties": {"show": lit(True)}}],
                              "dataPoint": colour_by_value(cls_label, {k: c for k, c in CLASS_COLOURS.items()
                                                                       if k not in ("Index fund", "Excluded")})}),
              [filter_in(cls_label, ["Index fund", "Excluded"], negate=True)]))
    v.append(((432, 196, W - 448, 330),
              visual("tableEx", {"Values": table_fields}, title="The closet indexers (lowest active share first)",
                     order=[(msr("Active Share (12m avg)"), 1)],
                     names={fund_label: "Fund", msr("Annual Fee Gap (Rs cr)"): "Fee gap (Rs cr/yr)"},
                     objects={"values": [fx(e24, msr("Excess Regular 24m Colour"), "fontColor"),
                                         fx(e12, msr("Excess Regular 12m Colour"), "fontColor")]}),
              [filter_in(class_main, CLOSET)]))
    v.append(((16, 540, W - 32, 160), textbox([(
        f"Closet = active share below {n['t']:.2f}. Over 24 months {n['beat24']} of these {n['closet']} funds beat the "
        f"Nifty 100 TRI after regular-plan fees; over the latest 12 months {n['trail12']} of the {n['closet']} trailed "
        f"it. The fee figure is what investors paid above an index fund, not money lost.", 12, False)]), []))
    return "The answer", v


def page_scatter(n: dict) -> tuple[str, list]:
    fund_label, cls_label = col("dim_fund", "fund_label"), col("dim_class", "class_label")
    gap = msr("Fee Gap pp (avg)")
    v = [title_box("Active share vs outcome",
                   f"Each dot is a fund, sized by regular-plan assets. Left of the {n['t']:.2f} line = closet indexer. "
                   f"Below zero = trailed the index after fees. The {n['floor']:.2f} line is a passive portfolio using "
                   f"SEBI's 20% outside-index allowance.")]
    v.append(((16, 72, 760, 632),
              visual("scatterChart", {"Category": [fund_label], "Series": [cls_label],
                                      "X": [msr("Active Share (12m avg)")], "Y": [msr("Excess Regular 24m")],
                                      "Size": [msr("Regular AUM (Rs cr)")]},
                     title="Active share (12m avg) vs regular-plan excess return over the TRI, 24m",
                     objects={"dataPoint": colour_by_value(cls_label, CLASS_COLOURS),
                              "xAxisReferenceLine": [ref_line(n["t"], "Closet threshold", n=1),
                                                     ref_line(n["floor"], "Passive floor", colour="#9AA0A6", n=2)],
                              "y1AxisReferenceLine": [ref_line(0.0, "Index", n=1)]}),
              [filter_in(col("dim_fund", "has_holdings"), [True])]))
    v.append(((792, 72, W - 808, 632),
              visual("barChart", {"Category": [fund_label], "Series": [cls_label], "Y": [gap]},
                     title="Regular-plan fee above an index fund (pp/yr), all eligible active funds",
                     order=[(gap, 2)],
                     objects={"dataPoint": colour_by_value(cls_label, CLASS_COLOURS),
                              "labels": [{"properties": {"show": lit(True)}}]}),
              [filter_in(col("dim_fund", "role"), ["active"]), filter_in(col("dim_fund", "eligible"), [True])]))
    return "Active share vs outcome", v


def page_fund(n: dict) -> tuple[str, list]:
    fund_label, plan_label = col("dim_fund", "fund_label"), col("dim_plan", "plan_label")
    in_window = col("dim_date", "in_window")
    v = [title_box("Fund detail", "Pick one fund and one plan. Lines are blank when more than one is selected.")]
    v.append(((16, 70, 460, 64), slicer(fund_label, "Dropdown", n["default_fund"], "Fund"),
              [filter_in(col("dim_fund", "role"), ["active"])]))
    v.append(((492, 70, 260, 64), slicer(plan_label, "Dropdown", "Regular plan", "Plan"), []))
    cards = [("Class at Threshold", f"Class (at {n['t']:.2f})"), ("Active Share (12m avg)", "Active share, 12m avg"),
             ("Fee Gap pp (avg)", "Fee above index fund, pp/yr"),
             ("Fee per Rs 1 lakh, 2y (avg)", "Fee per Rs 1 lakh over 2y, Rs"), ("Tracking Error 24m", "Tracking error, 24m")]
    for i, (m, t) in enumerate(cards):
        v.append(((16 + i * 252, 142, 240, 92), card(msr(m), t), []))
    lines = [
        ((16, 244, 616, 226), "Growth of 100: fund vs Nifty 100 TRI", col("dim_date", "date"),
         [msr("Fund Growth of 100"), msr("Index Growth of 100")], [filter_in(in_window, [True])], None),
        ((648, 244, 616, 226), "Active share by month (blank = no holdings in scope)", col("dim_date", "month_start"),
         [msr("Active Share (month)"), msr("Out-of-Index Weight (month)")],
         [filter_in(col("dim_date", "in_holdings_window"), [True])], n["t"]),
        ((16, 478, 616, 226), "Rolling 12m excess return and tracking error", col("fact_rolling", "month_end"),
         [msr("Rolling Excess Return"), msr("Rolling Tracking Error")], [], None),
        ((648, 478, 616, 226), "Expense ratio, pp/yr: fund vs index fund", col("dim_date", "date"),
         [msr("Fund TER pp"), msr("Index Fund TER pp")], [filter_in(in_window, [True])], None),
    ]
    for box, title, axis, values, filters, line in lines:
        objects = {"y1AxisReferenceLine": [ref_line(line, "Closet threshold")]} if line is not None else None
        v.append((box, visual("lineChart", {"Category": [axis], "Y": values}, title=title, objects=objects), filters))
    return "Fund detail", v


def page_robustness(n: dict) -> tuple[str, list]:
    fund_label = col("dim_fund", "fund_label")
    thr, under = col("fact_variant", "threshold"), col("fact_variant", "underperformance")
    vclass = msr("Variant Class")
    sens = [col("sensitivity", c) for c in ("threshold", "underperformance", "truly_active", "closet",
                                            "closet_underperforming")]
    v = [title_box("Robustness", "Does the answer survive a different threshold, active-share definition or return "
                                 "test? Move the slider; the matrix shows all 30 fixed variants.")]
    v.append(((16, 70, 420, 84), slicer(col("Threshold", "Threshold"), "Dropdown", n["t"], "Closet threshold"), []))
    v.append(((452, 70, 300, 84), slicer(col("fact_variant", "active_share_version"), "Dropdown", "main",
                                          "Active share version"), []))
    for i, (m, t) in enumerate([("Closet at Threshold", "Closet at slider"),
                                ("Closet Underperforming at Threshold", "of which underperforming"),
                                ("Truly Active at Threshold", "Truly active at slider")]):
        v.append(((768 + i * 168, 70, 160, 84), card(msr(m), t), []))
    v.append(((16, 164, 800, 540),
              visual("pivotTable", {"Rows": [fund_label], "Columns": [thr, under], "Values": [vclass]},
                     title="Class of each fund under every variant",
                     names={fund_label: "Fund", vclass: "Class"},
                     objects={"values": [fx(vclass, msr("Variant Colour"), "backColor"),
                                         fx(vclass, msr("Variant Font Colour"), "fontColor")],
                              "subTotals": [{"properties": {"rowSubtotals": lit(False),
                                                            "columnSubtotals": lit(False)}}]}),
              [filter_in(col("dim_fund", "has_holdings"), [True])]))
    v.append(((832, 164, W - 848, 380),
              visual("tableEx", {"Values": sens}, title="Fund counts by variant (main active share)",
                     order=[(sens[0], 1), (sens[1], 1)]),
              [filter_in(col("sensitivity", "active_share"), ["active_share_main_mean"])]))
    v.append(((832, 552, W - 848, 152), textbox([(
        f"No fund changes class for any threshold between {n['band_lo_txt']:.2f} and {n['band_hi_txt']:.2f}. "
        f"Changing the return window from 24 to 12 months moves {n['moved12']} of the {n['closet']} closet funds "
        f"from 'closet' to 'closet + underperforming'.", 11, False)]), []))
    return "Robustness", v


def page_method(n: dict) -> tuple[str, list]:
    bullets = [
        "Benchmark proxy. Active share is measured against a Nifty 100 index fund's disclosed portfolio (Bandhan), "
        "not NSE constituent weights; returns are measured against the Nifty 100 TRI.",
        f"Disclosure lag. Holdings ({n['holdings']}) are month-end snapshots, known from the 11th of the next month; "
        "trading inside the month is invisible. The classification describes the past and is not a forecast.",
        f"Scope. {n['held']} of {n['eligible']} eligible active large-cap funds have holdings in scope: the largest, "
        f"holding {n['aaum_pct']:.1f}% of the category's regular-plan assets. The other {n['eligible'] - n['held']} "
        "have returns and fees only. Small funds are often more active, so a count of closet indexers is biased upward.",
        f"Threshold. No fund's active share lies between {n['band_lo']:.3f} and {n['band_hi']:.3f}, so any threshold there "
        f"gives the same groups; {n['t']:.2f} is one. A passive portfolio using SEBI's 20% outside-index allowance scores {n['floor']:.2f}.",
        "Survivorship. No large-cap scheme closed or merged in the window; a scheme launched and closed inside it "
        "would be missed.",
        "Fees. The TER regime changed in Apr-2026 (brokerage and transaction costs moved inside the TER).",
    ]
    v = [title_box("Method and limitations", f"Window {n['window']}. Details in README.md and DECISIONS.md.")]
    v.append(((16, 72, W - 32, 480), textbox([("• " + b, 12, False) for b in bullets]), []))
    info = [col("build_info", c) for c in ("window_start", "window_end", "holdings_start", "navall_snapshot",
                                           "threshold_main", "generated_at")]
    v.append(((16, 566, W - 32, 136), visual("tableEx", {"Values": info}, title="Build"), []))
    return "Method and limitations", v


PAGES = [page_answer, page_scatter, page_fund, page_robustness, page_method]
PAGE_FILTERS = {"Fund detail": [filter_in(col("fact_rolling", "window"), ["12m"])]}


# ---------- checks and assembly

def fields_used(sv: dict) -> set[Field]:
    """Every field a visual reads, from its query and its formatting."""
    out = set()

    def walk(x):
        if isinstance(x, dict):
            for kind in ("Column", "Measure"):
                if kind in x and isinstance(x[kind], dict) and "Property" in x[kind]:
                    src = x[kind]["Expression"]["SourceRef"]
                    if "Entity" in src:
                        out.add(Field(src["Entity"], x[kind]["Property"], kind))
            for y in x.values():
                walk(y)
        elif isinstance(x, list):
            for y in x:
                walk(y)

    q = sv.get("prototypeQuery", {})
    al = {f["Name"]: f["Entity"] for f in q.get("From", [])}
    for item in q.get("Select", []) + [o["Expression"] for o in q.get("OrderBy", [])]:
        kind = "Measure" if "Measure" in item else "Column"
        out.add(Field(al[item[kind]["Expression"]["SourceRef"]["Source"]], item[kind]["Property"], kind))
    walk(sv.get("objects", {}))
    return out


def check(pages: list[tuple[str, list]], schemas: dict[str, list[tuple[str, str]]], measures: set[str]) -> None:
    problems = []
    for name, visuals in pages:
        boxes = []
        for box, sv, filters in visuals:
            x, y, w, h = box
            if x < 0 or y < 0 or x + w > W or y + h > H:
                problems.append(f"{name}: {sv['visualType']} at {box} is off the canvas")
            for o in boxes:
                if x < o[0] + o[2] and o[0] < x + w and y < o[1] + o[3] and o[1] < y + h:
                    problems.append(f"{name}: {sv['visualType']} at {box} overlaps {o}")
            boxes.append(box)
            used = fields_used(sv) | {Field(f["expression"]["Column"]["Expression"]["SourceRef"]["Entity"],
                                            f["expression"]["Column"]["Property"]) for f in filters}
            for f in used:
                if f.kind == "Measure" and f.prop not in measures:
                    problems.append(f"{name}: measure [{f.prop}] is not in measures.dax")
                if f.kind == "Column" and (f.entity not in schemas or f.prop not in dict(schemas[f.entity])):
                    problems.append(f"{name}: column {f.ref} is not in the model")
    if problems:
        raise ReportError("report pages are inconsistent with the model:\n  " + "\n  ".join(problems))


def container(page: str, i: int, box: Box, sv: dict, filters: list) -> dict:
    x, y, w, h = box
    name = _id(page, i)
    cfg = {"name": name, "layouts": [{"id": 0, "position": {"x": x, "y": y, "z": i * 1000, "width": w, "height": h,
                                                            "tabOrder": i * 1000}}],
           "singleVisual": sv}
    return {"x": x, "y": y, "z": i * 1000, "width": w, "height": h, "config": json.dumps(cfg),
            "filters": json.dumps(filters)}


def build_pages(powerbi: Path) -> list[tuple[str, list]]:
    n = page_numbers(powerbi)
    return [p(n) for p in PAGES]


def report_json(powerbi: Path, schemas: dict[str, list[tuple[str, str]]], measures: set[str]) -> str:
    pages = build_pages(powerbi)
    check(pages, schemas, measures)
    sections = []
    for k, (name, visuals) in enumerate(pages):
        sections.append({"name": "ReportSection" + _id("page", name)[:12], "displayName": name, "displayOption": 1,
                         "width": W, "height": H, "ordinal": k, "config": "{}",
                         "filters": json.dumps(PAGE_FILTERS.get(name, [])),
                         "visualContainers": [container(name, i, *v) for i, v in enumerate(visuals)]})
    return json.dumps({"config": json.dumps({"version": "5.37", "themeCollection": {}, "activeSectionIndex": 0}),
                       "layoutOptimization": 0, "resourcePackages": [], "sections": sections}, indent=2)
