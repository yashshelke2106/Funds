"""Prove a sheet's equity rows against the totals printed in it (DECISIONS D-A03, D-A04). Pure functions on one sheet.

The shared walker (src/ingest/portfolio_common.py) reads the rows and is not changed. It files a row by the section
label above it, and its equity check uses one total per sheet. That is right for V1's 17 funds. The other funds print
more kinds of block, and there one total can match while whole blocks are missed: Franklin India Dividend Yield prints
its REITs and its foreign shares, 18% of NAV, after an equity sub-total that matches on its own. So here:

  refile     moves three kinds of row to where the file itself says they belong: REIT and InvIT units (ISIN security
             types 25 and 23) and foreign shares in a foreign-share block are holdings; a row whose industry cell says
             'Stock Futures' is a future even when it is listed between shares (DSP Value's arbitrage block).
  reconcile  walks the sheet as a ledger. Every equity row must sit in a block that adds up to a total printed after
             it, or to a parent total. The file's equity total is the sum of the equity parts of those printed totals.
  leaks      lists rows left outside equity that look like a share or a trust unit. Any leak excludes the fund-month.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from src.ingest.portfolio_common import (GRAND_TOTAL_LABELS, TOTAL_COLON_RE, ParserConfig, map_header, row_label,
                                         scheme_key, section_core, starts, to_number)
from src.quality.holdings_checks import RECON_TOL_LAKH

UNIT_TYPES = ("25", "23")                            # ISIN characters 8-9: REIT units, InvIT units
FOREIGN_SHARE_LABELS = ("foreign equity securities", "foreign securities and")
FUND_UNIT_LABELS = ("foreign etf", "overseas mutual fund", "mutual fund unit", "exchange traded fund", "others",
                    "money market instruments")      # units of other funds; UTI lists its liquid-fund units in the last
CASH_WORDS = ("cash", "current asset", "treps", "repo", "receivable", "margin", "clearing corporation", "borrowing & lending")
SUB_LABELS = ("listed", "unlisted", "privately placed", "equity shares")   # parts of a block, not a new block


@dataclass(frozen=True)
class Line:
    row: int                                         # 1-based sheet row
    kind: str                                        # 'holding' | 'unfiled' | 'value' | 'label'
    label: str
    value: float | None


@dataclass(frozen=True)
class OpenRow:
    row: int
    value: float
    equity: bool
    block: int                                       # rises at every label row
    label: str                                       # the printed label of a cash line; '' for a holding


@dataclass(frozen=True)
class Reconciliation:
    parsed_lakh: float                               # sum of the equity rows
    stated_lakh: float | None                        # the file's own equity total; None when a block has no proof
    problem: str                                     # '' when every equity row is inside a matching printed total

    @property
    def gap_lakh(self) -> float | None:
        return None if self.stated_lakh is None else self.parsed_lakh - self.stated_lakh


def security_type(row: dict) -> str:
    """'25' for an Indian REIT ISIN; '' for a foreign ISIN or none. The convention is Indian only (D-056)."""
    code = row["isin"] or row["isin_raw"] or ""
    return code[7:9] if code.startswith("IN") else ""


def cell(row: list, cols: dict[str, int], key: str):
    return row[cols[key]] if key in cols and cols[key] < len(row) else None


def sheet_lines(grid: list[list], rows: list[dict], cfg: ParserConfig, title: str) -> list[Line]:
    """The sheet from its first header row down to the NAV row, one Line per non-empty row. Labels are read left of the
    quantity column only: Motilal and DSP print a sector table to the right of the holdings."""
    parsed = {r["source_row"]: r["market_value_lakh"] for r in rows}
    out, cols = [], None
    for i, row in enumerate(grid, start=1):
        if not any(v not in (None, "") for v in row):
            continue
        header = map_header(row)
        if header:
            cols = header
            continue
        if cols is None:
            continue
        label = row_label(row[:cols.get("quantity", len(row))])
        value = to_number(cell(row, cols, "mv"))
        total = TOTAL_COLON_RE.match(label)
        if starts(label, GRAND_TOTAL_LABELS) or label in cfg.extra_nav_labels or \
                (cfg.nav_row_is_scheme_total and total and scheme_key(total.group(1)) == scheme_key(title)):
            break
        if i in parsed:
            out.append(Line(i, "holding", label, parsed[i]))
        elif value is not None and to_number(cell(row, cols, "quantity")) is not None:
            out.append(Line(i, "unfiled", label, value))
        else:
            out.append(Line(i, "value" if value is not None else "label", label, value))
    return out


def block_labels(lines: list[Line]) -> dict[int, str]:
    """{sheet row: label of the block a holding sits in}, e.g. 'foreign equity securities'."""
    out, current = {}, ""
    for ln in lines:
        core = section_core(ln.label)
        if ln.kind == "label" and core and not starts(core, SUB_LABELS):
            current = core
        elif ln.kind == "holding":
            out[ln.row] = current
    return out


def refile(rows: list[dict], blocks: dict[int, str]) -> int:
    """Correct `section` in place where the row itself proves it. Returns the number of rows moved."""
    moved = 0
    new: dict[str, str | None]
    for r in rows:
        block, kind = blocks.get(r["source_row"], ""), str(r["industry"] or "").lower()
        foreign = bool(r["isin"]) and not r["isin"].startswith("IN")
        if r["section"] == "non_equity" and security_type(r) in UNIT_TYPES:
            new = dict(section="equity")
        elif r["section"] != "equity" and foreign and starts(block, FOREIGN_SHARE_LABELS):
            new = dict(section="equity", derivative_kind=None)
        elif r["section"] == "equity" and kind.startswith(("stock future", "index future")):
            new = dict(section="derivative", derivative_kind="index_future" if kind.startswith("index") else "stock_future")
        else:
            continue
        r.update(new)
        moved += 1
    return moved


def leaks(rows: list[dict], blocks: dict[int, str]) -> list[str]:
    """Rows outside equity that look like a share or a trust unit and are not units of another fund."""
    out = []
    for r in rows:
        code, block = r["isin"] or "", blocks.get(r["source_row"], "")
        share = code.startswith(("INE", "IN9")) and security_type(r) in ("01", *UNIT_TYPES)
        foreign = bool(code) and not code.startswith("IN") and not starts(block, FUND_UNIT_LABELS)
        if (r["section"] == "non_equity" and (share or foreign)) or (r["section"] == "derivative" and foreign):
            out.append(f"row {r['source_row']} '{r['instrument_name']}' ({code}) in block '{block}'")
    return out


def _closed_by(value: float, open_rows: list[OpenRow]) -> tuple[slice, float] | None:
    """The open rows a printed value adds up, and the value's equity part. Tried in order: every open row, the last
    block or blocks, the first block or blocks. Tata prints its equity total below a REIT block it leaves out, and
    adds that block in PORTFOLIO TOTAL. A block may also be totalled without the futures listed in it (DSP Value)."""
    n = len(open_rows)
    cuts = [i for i in range(1, n) if open_rows[i].block != open_rows[i - 1].block]
    for lo, hi in [(0, n)] + [(c, n) for c in reversed(cuts)] + [(0, c) for c in cuts]:
        run = open_rows[lo:hi]
        every, equity = math.fsum(r.value for r in run), math.fsum(r.value for r in run if r.equity)
        if run and abs(value - every) <= RECON_TOL_LAKH:
            return slice(lo, hi), value - (every - equity)
        if any(r.equity for r in run) and abs(value - equity) <= RECON_TOL_LAKH:
            return slice(lo, hi), value
    return None


def reconcile(lines: list[Line], rows: list[dict]) -> Reconciliation:
    """Match printed totals to the rows above them. A printed value closes open rows when they add up to it, alone
    (`_closed_by`) or together with totals already confirmed (a parent total). Any other value is a cash line and joins
    the open rows, but only under a cash label: a share printed without a quantity must not pass as cash."""
    section = {r["source_row"]: r["section"] for r in rows}
    parsed = math.fsum(r["market_value_lakh"] for r in rows if r["section"] == "equity")
    fail = lambda why: Reconciliation(parsed, None, why)
    stray = [ln.row for ln in lines if ln.kind == "unfiled"]
    if stray:
        return fail(f"sheet row {stray[0]} has a quantity and a value but no section label above it")
    open_rows: list[OpenRow] = []                    # not yet inside a printed total
    confirmed: list[float] = []                      # printed totals so far; a parent replaces its parts
    stated, miss, block = 0.0, "", 0
    for ln in lines:
        if ln.kind == "label":
            block += 1
            continue
        value = ln.value
        assert value is not None, f"sheet row {ln.row}: only a label may lack a value"
        if ln.kind == "holding":
            open_rows.append(OpenRow(ln.row, value, section[ln.row] == "equity", block, ""))
        else:
            hit = _closed_by(value, open_rows)
            if hit:
                closed, part = open_rows[hit[0]], hit[1]
                del open_rows[hit[0]]
                confirmed.append(value)
            else:
                every = math.fsum(r.value for r in open_rows)
                k = next((k for k in range(1, len(confirmed) + 1)
                          if abs(value - math.fsum(confirmed[-k:]) - every) <= RECON_TOL_LAKH), 0)
                if not k and value == 0:
                    continue                         # the zero total of an empty block
                if not k:
                    if "total" in ln.label and any(r.equity for r in open_rows) and not miss:
                        miss = (f"'{ln.label}' on sheet row {ln.row} prints Rs {value:,.2f} lakh but the rows above it "
                                f"add to Rs {every:,.2f} lakh")
                    open_rows.append(OpenRow(ln.row, value, False, block, ln.label))
                    continue
                closed = open_rows
                part = value - math.fsum(confirmed[-k:]) - math.fsum(r.value for r in closed if not r.equity)
                confirmed[-k:], open_rows = [value], []
            stated += part
            odd = [r for r in closed if r.label and not any(c in r.label for c in CASH_WORDS)]
            if odd and any(r.equity for r in closed):
                return fail(f"sheet row {odd[0].row} '{odd[0].label}' has a value but no quantity and is not a cash line")
    unproven = [r.row for r in open_rows if r.equity]
    if unproven:
        return fail(miss or f"no printed total covers the equity rows from sheet row {unproven[0]}")
    return Reconciliation(parsed, stated, "")
