"""Which funds and months a release needs portfolio files for. One definition, used by the inbox, status and the gates.

  headline    eligible active funds of an AMC the project has a parser for (17 for 2026-08, D-062)
  benchmark   the index fund chosen as the Nifty 100 weight proxy (D-010)
  reference   ETFs whose weights spread index futures (D-027, D-044)
Eligible funds without a parser are not needed; the coverage gate (G4) says how much of the assets they hold.
"""
from __future__ import annotations

import pandas as pd

from src import config
from src.ingest.universe import slugify

PARSERS = config.ROOT / "src" / "ingest" / "parsers"
COLS = ["fund_id", "scheme_name", "amc", "amc_slug", "role"]


def is_true(s: pd.Series) -> pd.Series:
    return s.astype(str).str.lower().eq("true")


def months() -> list[str]:
    return [str(p) for p in pd.period_range(config.HOLDINGS_START, config.WINDOW_END, freq="M")]


def has_parser(amc_slug: str) -> bool:
    return (PARSERS / f"{amc_slug}.py").exists()


def needed_funds() -> pd.DataFrame:
    """One row per fund whose portfolio the build needs for every month of the holdings window."""
    uni = pd.read_csv(config.REFERENCE / "universe.csv")
    uni["amc_slug"] = uni.amc.map(slugify)
    proxy = pd.read_csv(config.REFERENCE / "benchmark_proxy_selection.csv")
    head = uni[(uni.role == "active") & is_true(uni.eligible) & uni.amc_slug.map(has_parser)].assign(role="headline")
    bench = uni[uni.fund_id.isin(proxy.loc[is_true(proxy.selected_as_weight_proxy), "fund_id"])].assign(role="benchmark")
    ref = pd.read_csv(config.REFERENCE / "reference_portfolios.csv").assign(role="reference")
    ref["amc"] = ref.amc_slug.map(dict(zip(uni.amc_slug, uni.amc))).fillna(ref.amc_slug)
    return pd.concat([head[COLS], bench[COLS], ref[COLS]], ignore_index=True)
