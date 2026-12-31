"""Read every wanted portfolio out of the AMC workbooks already on disk (DECISIONS D-070..D-074).

One workbook holds up to 130 schemes, so sheets are handled one at a time: a sheet that fails becomes one excluded
fund-month with its reason and never costs the rest of the file. Rows come from the shared walker, unchanged; the block
ledger (src/coverage/blocks.py) then proves the equity rows against the totals printed in the sheet.

A scheme name on a contents sheet is not a portfolio. Such a match is counted and set aside when the scheme has its own
sheet in the same workbook; if it has none, the fund-month is written as excluded.
"""
from __future__ import annotations

import importlib
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from src import config
from src.coverage.blocks import block_labels, leaks, reconcile, refile, sheet_lines
from src.coverage.universe import title_index, title_key
from src.ingest.portfolio_common import (GRAND_TOTAL_LABELS, DerivativeExposureMismatch, ParsedSheet, ParserConfig,
                                         PortfolioFormatError, _is_zip, check_units, find_as_of, isin_valid, map_header,
                                         notes_table_futures, parse_sheet, read_grid, row_label, starts,
                                         stated_derivative_exposure)
from src.ingest.portfolios import exposure_exceptions, name_key, placeholder_isins, split_blocks
from src.quality.holdings_checks import RECON_TOL_LAKH

HEAD_ROWS = 12                                       # V1 looks for the title in the same rows (identify_scheme)
ISIN_FIXES = config.REFERENCE / "coverage_isin_fixes.csv"
ROW_COLS = ["fund_key", "month", "section", "derivative_kind", "sec_key", "isin", "instrument_name", "name_key", "industry",
            "quantity", "market_value_lakh", "weight_nav", "source_row"]
META_COLS = ["fund_key", "amc_slug", "month", "status", "reason", "nav_lakh", "equity_weight_raw", "recon_gap_lakh",
             "exposure_gap_lakh", "rows_moved", "source_file", "source_sheet"]


@dataclass
class Portfolios:
    rows: pd.DataFrame                               # one line per holding of every fund-month that passed
    meta: pd.DataFrame                               # one line per fund-month found, passed or excluded
    contents: list[str] = field(default_factory=list)      # contents-sheet matches set aside
    outside_window: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- reading and matching
def find_title(grid: list[list], index: dict[str, str]) -> tuple[str, str] | None:
    """(portfolio key, title) from the cells above the holdings header. Below it a scheme name is a holding: a fund of
    funds that owns 'Nippon India ETF Nifty 100' is not that ETF."""
    for row in grid[:HEAD_ROWS]:
        if map_header(row):
            return None
        for v in row:
            if isinstance(v, str) and v.strip() and title_key(v) in index:
                return index[title_key(v)], v.strip()
    return None


def matching_sheets(path: Path, cfg: ParserConfig, index: dict[str, str]) -> dict[str, tuple[str, str, list[list]]]:
    """{sheet: (portfolio key, title, grid)} for the sheets whose title is wanted. For .xlsx only the first rows of the
    other sheets are read, which takes a third of the time of read_grid and returns identical rows."""
    if path.suffix.lower() in (".xlsx", ".xlsm", ".xls") and _is_zip(path) and not cfg.block_start:
        import openpyxl
        out = {}
        with open(path, "rb") as fh:                 # a file object, because Nippon names .xlsx files '.xls' (D-034)
            for ws in openpyxl.load_workbook(fh, read_only=True, data_only=True).worksheets:
                hit = find_title([list(r) for r in ws.iter_rows(max_row=HEAD_ROWS, values_only=True)], index)
                if hit:
                    out[ws.title] = (*hit, [list(r) for r in ws.iter_rows(values_only=True)])
        return out
    grids = split_blocks(read_grid(path), cfg.block_start)
    return {s: (*hit, g) for s, g in grids.items() if (hit := find_title(g, index))}


# ---------------------------------------------------------------- one sheet
def isin_fixes(path: Path = ISIN_FIXES) -> dict[tuple[str, str], str]:
    """{(code printed, company name key or ''): ISIN}: V1's placeholder codes (D-039) plus coverage's, with evidence."""
    out = {(code, ""): isin for code, isin in placeholder_isins().items()}
    for r in pd.read_csv(path, dtype=str, keep_default_na=False).itertuples():
        if not isin_valid(r.isin):
            raise PortfolioFormatError(f"{path.name}: '{r.isin}' is not a valid ISIN")
        out[(r.isin_raw, r.name_key)] = r.isin
    return out


def repeated_isins(equity: list[dict]) -> str:
    """'' or why rows sharing an ISIN cannot be added. The same company with different quantities is two lots of one
    share (Motilal's locked-in lots, DSP Value's arbitrage lots), and both are inside a printed total, so they add up."""
    by_isin: dict[str, list[dict]] = {}
    for r in equity:
        if r["isin"]:
            by_isin.setdefault(r["isin"], []).append(r)
    for isin, rs in by_isin.items():
        names, at = sorted({r["name_key"] for r in rs}), ", ".join(str(r["source_row"]) for r in rs)
        if len(names) > 1:
            return f"ISIN {isin} is printed for different companies on sheet rows {at}: {'; '.join(names)}"
        if len({(r["quantity"], r["market_value_lakh"]) for r in rs}) < len(rs):
            return f"ISIN {isin} is listed twice with the same quantity and value on sheet rows {at}"
    return ""


def parse_above_notes(grid: list[list], cfg: ParserConfig, title: str, refusal: PortfolioFormatError) -> ParsedSheet:
    """The walker refuses a sheet whose SEBI note repeats the futures in a table with no quantities (Sundaram Multi Cap,
    Jun and Aug-2026). The part down to the NAV row is the whole portfolio when the note's futures are the ones already
    listed there, matched one to one on price. If they are not, the walker's refusal stands."""
    nav = next((i for i, row in enumerate(grid) if starts(row_label(row), GRAND_TOTAL_LABELS)), None)
    if nav is None:
        raise refusal
    ps = parse_sheet(grid[:nav + 1], cfg, title)
    futures = [r for r in ps.rows if r["section"] == "derivative" and r["quantity"]]
    listed = sorted(r["market_value_lakh"] * 1e5 / r["quantity"] for r in futures)
    noted = sorted(f["current_price"] for f in notes_table_futures(grid[nav + 1:]))
    stated = stated_derivative_exposure(grid)
    if len(noted) != len(listed) or any(abs(a / b - 1) > 0.001 for a, b in zip(noted, listed)) or \
            (stated is not None and abs(math.fsum(abs(r["market_value_lakh"]) for r in futures) - stated) > 0.05):
        raise refusal
    return ps


def parse_portfolio(grid: list[list], cfg: ParserConfig, title: str, fixes: dict[tuple[str, str], str],
                    documented: set[str]) -> tuple[dict, list[dict]]:
    """(meta, rows) of one sheet. Raises PortfolioFormatError with the reason when any check fails. `documented` holds the
    months for which V1 lists a derivative-exposure exception for this portfolio (D-036)."""
    exposure_gap = 0.0
    try:
        ps = parse_sheet(grid, cfg, title)
    except DerivativeExposureMismatch as e:
        if e.parsed_sheet is None or e.parsed_sheet.as_of.strftime("%Y-%m") not in documented:
            raise
        ps = e.parsed_sheet
        exposure_gap = e.stated - e.parsed
    except PortfolioFormatError as e:
        if "unmapped derivatives" not in str(e):
            raise
        ps = parse_above_notes(grid, cfg, title, e)
    check_units(ps, cfg)
    for r in ps.rows:
        r["name_key"] = name_key(r["instrument_name"])
        fixed = fixes.get((r["isin_raw"], "")) or fixes.get((r["isin_raw"], r["name_key"]))
        r["isin"] = fixed or r["isin"]
    lines = sheet_lines(grid, ps.rows, cfg, title)
    blocks = block_labels(lines)
    walker_equity = math.fsum(r["market_value_lakh"] for r in ps.rows if r["section"] == "equity")
    moved = refile(ps.rows, blocks)
    rec = reconcile(lines, ps.rows)
    gap = rec.gap_lakh
    if gap is None and not moved and ps.reported_equity_total_lakh is not None:
        gap = walker_equity - ps.reported_equity_total_lakh      # V1's rule: ICICI prints totals on header rows (D-017)
        if abs(gap) > RECON_TOL_LAKH:
            gap = None
    if gap is None:
        raise PortfolioFormatError(f"equity rows do not reconcile: {rec.problem}")
    if abs(gap) > RECON_TOL_LAKH:
        raise PortfolioFormatError(f"equity rows differ from the file's own total by Rs {gap:,.2f} lakh")
    leaked = leaks(ps.rows, blocks)
    if leaked:
        raise PortfolioFormatError(f"{len(leaked)} holding(s) outside the equity section, first: {leaked[0]}")
    equity = [r for r in ps.rows if r["section"] == "equity"]
    problem = repeated_isins(equity)
    if problem:
        raise PortfolioFormatError(problem)
    for r in ps.rows:
        r["weight_nav"] = r["market_value_lakh"] / ps.nav_lakh
        r["sec_key"] = r["isin"] or f"NOISIN:{r['name_key']}"
    meta = dict(month=ps.as_of.strftime("%Y-%m"), nav_lakh=ps.nav_lakh, recon_gap_lakh=gap, exposure_gap_lakh=exposure_gap,
                equity_weight_raw=math.fsum(r["weight_nav"] for r in equity), rows_moved=moved)
    return meta, ps.rows


# ---------------------------------------------------------------- one workbook, then all of them
def sheet_month(grid: list[list]) -> str:
    """The month of a sheet that did not parse; '' if it has no readable date."""
    try:
        return find_as_of(grid).strftime("%Y-%m")
    except PortfolioFormatError:
        return ""


def parse_workbook(path: Path, cfg: ParserConfig, index: dict[str, str], fixes: dict[tuple[str, str], str],
                   v1_ids: dict[str, str]) -> tuple[list[dict], list[dict], list[str]]:
    """(metas, rows, contents-sheet matches) of one file."""
    where = f"{cfg.amc_slug}/{path.name}"
    named = re.match(r"^(\d{4}-\d{2})__", path.name)
    metas, rows, listed, exceptions = [], [], [], exposure_exceptions()
    for sheet, (key, title, grid) in matching_sheets(path, cfg, index).items():
        if sheet in cfg.skip_sheets or not any(map_header(r) for r in grid):
            listed.append((sheet, key))
            continue
        base = dict(fund_key=key, amc_slug=cfg.amc_slug, source_file=where, source_sheet=sheet)
        known = {m for fund, m in exceptions if fund == v1_ids.get(key)}
        try:
            meta, got = parse_portfolio(grid, cfg, title, fixes, known)
            if named and named.group(1) != meta["month"]:
                raise PortfolioFormatError(f"file name says {named.group(1)} but the sheet is dated {meta['month']}")
        except PortfolioFormatError as e:            # bad sheet, not a bug: anything else must stop the run
            metas.append(dict(base, month=sheet_month(grid), status="excluded",
                              reason=str(e).removeprefix(f"{title}: ")))
            continue
        metas.append(dict(base, **meta, status="ok", reason=""))
        rows += [dict(r, fund_key=key, month=meta["month"]) for r in got]
    months = Counter(m["month"] for m in metas if m["month"])
    file_month = months.most_common(1)[0][0] if months else (named.group(1) if named else "")
    for m in metas:
        m["month"] = m["month"] or file_month
    own, contents = {m["fund_key"] for m in metas}, []
    for sheet, key in listed:
        contents.append(f"{where}[{sheet}]: {key}")
        if key not in own:
            contents.pop()
            metas.append(dict(fund_key=key, amc_slug=cfg.amc_slug, source_file=where, source_sheet=sheet, month=file_month,
                              status="excluded", reason=f"named on contents sheet '{sheet}' but the workbook has no portfolio "
                                                        "sheet for it"))
    return metas, rows, contents


def exclude(meta: pd.DataFrame, where: pd.Series, reason: str | pd.Series) -> None:
    """Mark fund-months excluded in place. A row that is already excluded keeps its first reason."""
    where = where & (meta["status"] == "ok")
    meta.loc[where, "reason"] = reason if isinstance(reason, str) else reason[where]
    meta.loc[where, "status"] = "excluded"


def run(targets: pd.DataFrame, aliases: pd.DataFrame, raw: Path = config.RAW_PORTFOLIOS) -> Portfolios:
    """Parse every wanted portfolio under data/raw/portfolios. `targets` has one row per scheme: fund_key, v1_fund_id,
    amc_slug, scheme_name, in_universe."""
    v1_ids = dict(zip(targets["fund_key"], targets["v1_fund_id"]))
    fixes, metas, rows, contents = isin_fixes(), [], [], []
    for folder in sorted(p for p in raw.iterdir() if p.is_dir()):
        files = sorted(f for f in folder.iterdir() if f.is_file() and not f.name.startswith((".", "~$")))
        index = title_index(targets, folder.name, aliases) if files else {}
        if not index:
            continue
        cfg = importlib.import_module(f"src.ingest.parsers.{folder.name}").CONFIG
        for f in files:
            m, r, c = parse_workbook(f, cfg, index, fixes, v1_ids)
            metas, rows, contents = metas + m, rows + r, contents + c
    meta = pd.DataFrame(metas, columns=META_COLS)
    twice = meta.duplicated(["fund_key", "month"], keep=False)
    files_of = meta.groupby(["fund_key", "month"])["source_file"].transform(lambda s: " and ".join(sorted(set(s))))
    exclude(meta, twice, "two sheets hold this fund-month; remove one: " + files_of)
    meta = meta[~meta.duplicated(["fund_key", "month"])].reset_index(drop=True)
    lo, hi = config.HOLDINGS_START.strftime("%Y-%m"), config.WINDOW_END.strftime("%Y-%m")
    inside = meta["month"].between(lo, hi)
    outside = [f"{r.source_file}[{r.source_sheet}]: {r.fund_key} {r.month}" for r in meta[~inside].itertuples()]
    return Portfolios(pd.DataFrame(rows, columns=ROW_COLS), meta[inside].reset_index(drop=True), contents, outside)
