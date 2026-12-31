"""Active share for every fund-month, with V1's rules and V1's metric functions (DECISIONS D-A04, D-A06, D-A09).

Weights (both scaled to 1):
  main         equity + net stock futures on the underlying share + NIFTY / BANK NIFTY futures spread over that index's
               constituents in the same month (D-020, D-027, D-044)
  equity_only  equity alone
Left out of both: options, and Indian securities that are neither ordinary shares nor REIT/InvIT units. As in V1, such a
security is taken out of the benchmark too, but only when the fund itself holds it.
Options and futures on any other index are never allocated. Their gross weight is reported, and above 1% of NAV the
fund-month is excluded: too much of its exposure is unknown.
"""
from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

from src.analysis.core import decompose
from src.coverage.benchmarks import Weights, is_ordinary
from src.coverage.ingest import exclude
from src.coverage.universe import CoverageError, strip_notes
from src.ingest.portfolio_common import OPTION_RE
from src.ingest.portfolios import name_key
from src.metrics import core
from src.quality.holdings_checks import INDEX_FUTURE_REFERENCE, index_future_key

MONTH_METRICS = ["active_share_main", "active_share_equity_only", "out_of_index_weight", "n_holdings",
                 "unallocated_derivative_weight", "long_only"]
MAX_UNALLOCATED = 0.01
FUTURE_PRICE_BAND = (0.75, 1.25)                     # future price / share price; real futures here stay within 8%
# Fund-months where V1 left an option in the weights, at most 0.004% of NAV each. V1's numbers are frozen, so the same rows
# stay in here: ICICI's covered-call row (V1's rule to drop it never matches: it compares '2025-11-01 00:00:00' with
# '2025-11-01'), and one NTPC option that Tata's '^' marker made look like a future.
V1_KEPT_OPTIONS = {("icici_prudential_lc", "2025-11"), ("icici_prudential_lc", "2025-12"), ("tata_lc", "2026-02")}
MONTH_YEAR_RE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)-(\d{4})\b", re.I)
EXCHANGE_CODE_RE = re.compile(r"^([A-Z&]+)NSE[A-Z]{3}\d{4}FUT$")


class Shares:
    """Fully paid ordinary shares seen in any portfolio, by month: what a stock future can be mapped to. Restricting it to
    'INE' ISINs of type 01 keeps out Bharti Airtel's partly paid share (IN9397D01014) and Samvardhana Motherson's
    debenture (INE775A08105), which carry the same company names."""

    def __init__(self, rows: pd.DataFrame):
        eq = rows[(rows["section"] == "equity") & rows["isin"].notna()]
        eq = eq[eq["isin"].str.startswith("INE") & (eq["isin"].str[7:9] == "01") & (eq["quantity"] != 0)]
        price = (eq["market_value_lakh"] * 1e5 / eq["quantity"]).groupby([eq["month"], eq["isin"]]).median()
        self.price = price.to_dict()
        self.by_month: dict[tuple[str, str], set[str]] = {}
        self.ever: dict[str, set[str]] = {}
        for m, k, i in eq[["month", "name_key", "isin"]].drop_duplicates().itertuples(index=False):
            for key in {k, k.replace(" ", "")}:
                self.by_month.setdefault((m, key), set()).add(i)
                self.ever.setdefault(key, set()).add(i)

    def underlying(self, month: str, name: str, own_isin: str | None, price: float) -> str | None:
        """V1's order (D-020, D-039): the ISIN printed on the row, the company name in the same month, the name in any
        month. Several shares under one name in a month: the one whose price fits the future's, if only one does."""
        if own_isin and any(i == own_isin for _, i in self.price):
            return own_isin
        code = EXCHANGE_CODE_RE.match(name.strip())
        texts = [code.group(1)] if code else [name, strip_notes(name)]     # 'Coforge Ltd (Pre NIIT ...) JUL-2026'
        keys = [name_key(MONTH_YEAR_RE.sub(r"\1 \2", t)) for t in texts]
        found = next((s for k in keys if (s := self.by_month.get((month, k)))), None) or \
            next((s for k in keys if (s := self.ever.get(k))), set())
        if len(found) > 1:
            found = {i for i in found if self.fits(month, i, price)}
        return next(iter(found)) if len(found) == 1 else None

    def fits(self, month: str, isin: str, price: float) -> bool:
        share = self.price.get((month, isin))
        return share is None or FUTURE_PRICE_BAND[0] <= price / share <= FUTURE_PRICE_BAND[1]


def is_option(row) -> bool:
    """An option by the walker's label, or a row without an ISIN in the equity block named as one: ICICI's 'Covered call',
    SBI's '(Call Option)' (D-041, D-055)."""
    return row.derivative_kind == "option" or (row.section == "equity" and not isinstance(row.isin, str)
                                               and bool(OPTION_RE.search(row.instrument_name)))


def fund_weights(rows: Iterable, month: str, v1_id: str, shares: Shares,
                 index_weights: Mapping[tuple[str, str], Weights]) -> tuple[Weights, Weights, float, str]:
    """(main, equity_only, unallocated gross weight, problem) as fractions of NAV, before exclusions and scaling."""
    as_v1 = (v1_id, month) in V1_KEPT_OPTIONS
    main: Weights = {}
    equity: Weights = {}
    unallocated: list[float] = []

    def add(d: Weights, k: str, w: float) -> None:
        d[k] = d.get(k, 0.0) + w

    for r in rows:
        if is_option(r) and not (as_v1 and r.section == "equity"):
            unallocated.append(abs(r.weight_nav))
        elif r.section == "equity":
            add(equity, r.sec_key, r.weight_nav)
            add(main, r.sec_key, r.weight_nav)
        elif r.derivative_kind == "index_future":
            ref = INDEX_FUTURE_REFERENCE.get(index_future_key(r.instrument_name) or "")
            if ref is None:
                unallocated.append(abs(r.weight_nav))
            elif (ref, month) not in index_weights:
                return {}, {}, 0.0, f"index future '{r.instrument_name}' has no {ref} weights for {month}"
            else:
                for k, w in index_weights[ref, month].items():
                    add(main, k, r.weight_nav * w)
        elif r.derivative_kind == "stock_future":
            price = r.market_value_lakh * 1e5 / r.quantity if r.quantity else math.nan
            isin = shares.underlying(month, r.instrument_name, r.isin if isinstance(r.isin, str) else None, price)
            if isin is None:
                return {}, {}, 0.0, f"stock future '{r.instrument_name}' matches no fully paid share held by any fund"
            if shares.fits(month, isin, price) or as_v1:
                add(main, isin, r.weight_nav)
            else:
                # not the price of that share: an option premium (Tata's notes call the row '-OPT-') or a wrong name
                # (Sundaram Jun-2026 lists 'Coforge' at the price its own note gives for KEI Industries)
                unallocated.append(abs(r.weight_nav))
    return main, equity, math.fsum(unallocated), ""


def scaled(w: Weights, drop: Iterable[str]) -> Weights:
    return {k: v for k, v in core.renormalise(w, drop)[0].items() if v != 0}


def fund_months(rows: pd.DataFrame, meta: pd.DataFrame, bench: Mapping[str, Mapping[str, Weights]],
                index_weights: Mapping[tuple[str, str], Weights]
                ) -> tuple[pd.DataFrame, dict[tuple[str, str], tuple[Weights, Weights]]]:
    """Metrics for each reconciled fund-month in `meta` (needs v1_fund_id, benchmark_id), and the exclusions only visible
    now. Returns (meta with metrics, {(fund, month): (main weights, benchmark weights)})."""
    shares = Shares(rows)
    held = dict(list(rows.groupby(["fund_key", "month"])))
    meta, kept, found = meta.copy(), {}, []
    for f in meta.itertuples():
        out: dict[str, Any] = dict(problem="")
        found.append(out)
        if f.status != "ok":
            continue
        if f.month not in bench[f.benchmark_id]:
            out["problem"] = f"no {f.benchmark_id} benchmark portfolio for {f.month}"
            continue
        main, equity, loose, out["problem"] = fund_weights(held[f.fund_key, f.month].itertuples(), f.month, f.v1_fund_id,
                                                           shares, index_weights)
        loose += abs(f.exposure_gap_lakh) / f.nav_lakh
        if not out["problem"] and loose > MAX_UNALLOCATED:
            out["problem"] = (f"options and unsupported index futures are {loose:.2%} of NAV, above the "
                              f"{MAX_UNALLOCATED:.0%} limit")
        if out["problem"]:
            continue
        drop = {k for k in main if not is_ordinary(k)}
        w_main, w_eq, w_bench = scaled(main, drop), scaled(equity, drop), scaled(bench[f.benchmark_id][f.month], drop)
        d = decompose(w_main, w_bench)
        out.update(active_share_main=d["active_share"], out_of_index_weight=d["out_of_index_weight"],
                   active_share_equity_only=core.active_share(w_eq, w_bench), n_holdings=len(w_eq),
                   unallocated_derivative_weight=loose, long_only=min(w_main.values()) >= 0)
        kept[f.fund_key, f.month] = (w_main, w_bench)
    m = pd.DataFrame(found, index=meta.index, columns=["problem", *MONTH_METRICS])
    exclude(meta, m["problem"] != "", m["problem"])
    return check(meta.join(m.drop(columns="problem"))), kept


def check(fm: pd.DataFrame) -> pd.DataFrame:
    """Rules every reported number must obey. Weights summing to 1 is enforced inside core.active_share."""
    ok = fm[fm["status"] == "ok"]
    a = ok["active_share_main"]
    bad = ok[a.isna() | ~a.between(0, 1) | ~ok["active_share_equity_only"].between(0, 1)
             | (ok["long_only"].astype(bool) & (a < ok["out_of_index_weight"] - 1e-9))]
    if len(bad):
        raise CoverageError(f"active share breaks its own bounds: {bad[['fund_key', 'month']].values.tolist()[:10]}")
    return fm
