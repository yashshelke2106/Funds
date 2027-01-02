"""Charts and tables of the project overview, reports/overview.html, drawn from the same figures as the memo.

The `report` step fills reports/templates/overview.html. The PDF beside it is printed from that page with Chrome
(`npm run overview` in site/), and carries the page's hash, so a test notices when the two no longer match (D-109).
Two colours carry data, as on the website: indigo for index-like funds, marigold for more active ones.
"""
from __future__ import annotations

from html import escape

import pandas as pd

from src.report.numbers import CLOSET, MINUS, NOT_CLASSIFIED, UNDER

INDIGO, MARIGOLD = "#3c55a5", "#bd7a00"
ROW, NAME = 25, 176                 # px: height of a row, width of the fund names


def short(label: str) -> str:
    return escape(label.replace(" Large Cap", "").replace("Aditya Birla Sun Life", "Aditya Birla SL"))


def colour(cls: str) -> str:
    return INDIGO if cls in (CLOSET, UNDER) else MARIGOLD


def sign(x: float) -> str:
    return (MINUS if x < 0 else "+") + f"{abs(x):.2f}"


def text(x: float, y: float, s: str, anchor: str = "start", css: str = "") -> str:
    return f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="{anchor}"{f" class={css!r}" if css else ""}>{s}</text>'


def bar(x: float, y: float, w: float, fill: str) -> str:
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{max(w, 1):.1f}" height="14" rx="2" fill="{fill}"/>'


def line(x: float, y0: float, y1: float, css: str = "axis") -> str:
    return f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{y0:.1f}" y2="{y1:.1f}" class="{css}"/>'


def svg(width: float, height: float, parts: list[str], says: str) -> str:
    return (f'<svg viewBox="0 0 {width:.0f} {height:.0f}" width="{width:.0f}" height="{height:.0f}" role="img" '
            f'aria-label="{escape(says)}">' + "".join(parts) + "</svg>")


def names(rows: pd.DataFrame, top: float) -> list[str]:
    return [text(NAME - 10, top + i * ROW + 11.8, short(r.label), "end", "flagged" if r.class_main == UNDER else "")
            for i, r in enumerate(rows.itertuples())]


def active_share_chart(k: pd.DataFrame, threshold: float, passive: float) -> str:
    top, scale, k = 34, 720, k.sort_values("active_share_main_mean")
    at = lambda x: NAME + x * scale
    parts = [line(NAME, top - 6, top + len(k) * ROW)] + names(k, top)
    for x, what in ((passive, "passive"), (threshold, "line")):
        parts += [line(at(x), top - 6, top + len(k) * ROW, "mark"), text(at(x), top - 14, f"{what} {x:.2f}", "middle", "note")]
    for i, r in enumerate(k.itertuples()):
        y, x = top + i * ROW, r.active_share_main_mean
        parts += [bar(NAME, y, x * scale, colour(r.class_main)), text(at(x) + 7, y + 11.8, f"{x:.2f}", css="value")]
    return svg(NAME + 0.80 * scale, top + len(k) * ROW + 4, parts, "Active share of each fund against the Nifty 100, lowest first")


def fee_chart(k: pd.DataFrame) -> str:
    top, scale, k = 8, 330, k.sort_values("gap_pp_regular_vs_bandhan")
    parts = [line(NAME, top - 6, top + len(k) * ROW)] + names(k, top)
    for i, r in enumerate(k.itertuples()):
        y, x = top + i * ROW, r.gap_pp_regular_vs_bandhan
        parts += [bar(NAME, y, x * scale, colour(r.class_main)),
                  text(NAME + x * scale + 7, y + 11.8, f"{x:.2f}<tspan class='more'>  ₹{r.annual_cost_rs_crore_at_q4fy26_aaum:,.0f} cr a year</tspan>")]
    return svg(NAME + 1.52 * scale + 150, top + len(k) * ROW + 4, parts, "Yearly fee of each fund's regular plan above an index fund, in percentage points")


def returns_chart(k: pd.DataFrame) -> str:
    """The same funds in the same order over two windows, so that the change of sign can be seen."""
    top, scale, k = 40, 25, k.sort_values("active_share_main_mean")
    panels = ((NAME + 130, "excess_regular_24m", "24 months"), (NAME + 455, "excess_regular_12m", "latest 12 months"))
    parts = names(k, top)
    for zero, column, title in panels:
        parts += [text(zero, 14, title, "middle", "head"), line(zero, top - 8, top + len(k) * ROW)]
        for i, r in enumerate(k.itertuples()):
            x, y = getattr(r, column) * 100, top + i * ROW
            parts += [bar(zero + min(x, 0) * scale, y, abs(x) * scale, colour(r.class_main)),
                      text(zero + x * scale + (-7 if x < 0 else 7), y + 11.8, sign(x), "end" if x < 0 else "start")]
    return svg(NAME + 680, top + len(k) * ROW + 4, parts, "Yearly return of each regular plan minus the index, over 24 months and over the latest 12")


def table(k: pd.DataFrame) -> str:
    head = ("Fund", "Active share", "Fee above index fund", "Return minus index, 24 months", "t", "Latest 12 months", "₹ cr a year", "Group")
    rows = [(short(r.label), f"{r.active_share_main_mean:.2f}", f"{r.gap_pp_regular_vs_bandhan:.2f}", sign(r.excess_regular_24m * 100),
             sign(r.t_regular_24m), sign(r.excess_regular_12m * 100), f"{r.annual_cost_rs_crore_at_q4fy26_aaum:,.0f}",
             "More active" if r.class_main not in (CLOSET, UNDER) else "Index-like, behind" if r.class_main == UNDER else "Index-like")
            for r in k.sort_values("active_share_main_mean").itertuples()]
    cells = lambda tag, row: "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in row) + "</tr>"
    return "<table><thead>" + cells("th", head) + "</thead><tbody>" + "".join(cells("td", r) for r in rows) + "</tbody></table>"


def figures(d: pd.DataFrame, passive: float) -> dict[str, str]:
    k = d[d.class_main != NOT_CLASSIFIED]
    t = float(k.threshold_main.iloc[0])
    return {"chart_active_share": active_share_chart(k, t, passive), "chart_fees": fee_chart(k),
            "chart_returns": returns_chart(k), "overview_table": table(k)}
