"""Benchmark weights from real index-fund portfolios on disk (DECISIONS D-075, D-076).

Four indices have index funds or ETFs in the workbooks: Nifty 100, Nifty 500, Nifty Midcap 150, Nifty Smallcap 250. One
real portfolio stands in for each index, picked by a fixed rule:
  Nifty 100   V1's proxy (D-010), so V1's funds keep V1's benchmark.
  the others  of all portfolios tracking exactly that index, those with the most study months; among them the one with the
              smallest mean active share against all the others, i.e. the portfolio in the middle. Ties go to the first name.
No portfolio of Nifty LargeMidcap 250 or Nifty500 Multicap 50:25:25 is on disk. Those two are built from the component
portfolios with the published weights. The real indices reset to those weights every quarter; between resets they drift
with prices, and that drift is not modelled.
"""
from __future__ import annotations

import itertools
import math
import re

import pandas as pd

from src import config
from src.coverage.blocks import UNIT_TYPES
from src.coverage.ingest import Portfolios
from src.coverage.universe import BENCHMARK_OF, CATEGORY_ORDER, CoverageError, fund_key, strip_notes
from src.ingest.universe import slugify
from src.metrics import core

Weights = dict[str, float]
INDEX_NAME = {                                       # what must follow 'Nifty' in the scheme name, and nothing else
    "nifty100": r"100", "nifty500": r"500", "nifty_midcap150": r"mid ?cap ?150", "nifty_smallcap250": r"small ?cap ?250"}
LABEL = {"nifty100": "Nifty 100", "nifty_largemidcap250": "Nifty LargeMidcap 250", "nifty_midcap150": "Nifty Midcap 150",
         "nifty_smallcap250": "Nifty Smallcap 250", "nifty500": "Nifty 500",
         "nifty500_multicap_50_25_25": "Nifty500 Multicap 50:25:25"}
COMPOSITES = {"nifty_largemidcap250": {"nifty100": 0.50, "nifty_midcap150": 0.50},
              "nifty500_multicap_50_25_25": {"nifty100": 0.50, "nifty_midcap150": 0.25, "nifty_smallcap250": 0.25}}
BENCHMARK_COLS = ["benchmark_id", "label", "categories", "built_from", "rule", "months", "n_constituents_latest"]
PAIR_COLS = ["benchmark_id", "index_fund_a", "index_fund_b", "month", "active_share_between"]
SELECTION_CSV = config.REFERENCE / "coverage_proxy_selection.csv"


def index_schemes(navall: pd.DataFrame) -> pd.DataFrame:
    """Index funds and ETFs that track exactly one of the four indices, found by AMFI name: '<AMC brand> [ETF] Nifty
    <index> [Index Fund | ETF | Exchange Traded Fund]' and no other word, so 'Momentum', 'Quality', 'Equal Weight', 'Low
    Volatility' and 'Value' variants cannot match. V1's two futures references (D-027, D-044) are added by name."""
    a = navall[navall["amc"].notna()][["amc", "scheme_name"]].drop_duplicates()
    rows = []
    for amc, name in zip(a["amc"], a["scheme_name"]):
        words = re.sub(r"[^a-z0-9]+", " ", strip_notes(name).lower()).strip()
        brand = set(re.sub(r"[^a-z0-9]+", " ", amc.lower()).split()) | {"etf"}
        for index_id, tail in INDEX_NAME.items():
            m = re.fullmatch(rf"([a-z ]+?) ?nifty ?{tail}(?: index fund| etf| exchange traded fund)?", words)
            if m and set(m.group(1).split()) <= brand:
                rows.append((amc, slugify(amc), re.sub(r"\s+", " ", name).strip(), index_id))
    out = pd.DataFrame(rows, columns=["amc", "amc_slug", "scheme_name", "index_id"])
    ref = pd.read_csv(config.REFERENCE / "reference_portfolios.csv")
    out = pd.concat([out, ref[["amc_slug", "scheme_name"]].assign(index_id=ref["fund_id"])], ignore_index=True)
    sm = pd.read_csv(config.REFERENCE / "scheme_map.csv")
    v1 = dict(zip(zip(sm["amc"], sm["scheme_name"]), sm["fund_id"]))
    out["v1_fund_id"] = [v1.get((a, s), "") for a, s in zip(out["amc"], out["scheme_name"])]
    out["fund_key"] = out["scheme_name"].map(fund_key)
    out["in_universe"] = True
    return out


def is_ordinary(sec_key: str) -> bool:
    """False for an Indian ISIN that is neither an ordinary share nor a REIT/InvIT unit: preference shares (04),
    debentures (08), rights (20). Foreign ISINs and rows without an ISIN are holdings (D-031, D-055, D-056)."""
    return not sec_key.startswith("IN") or sec_key[7:9] in ("01", *UNIT_TYPES)


def portfolio_weights(rows: pd.DataFrame) -> dict[tuple[str, str], Weights]:
    """{(portfolio, month): equity weights scaled to 1}."""
    eq = rows[rows["section"] == "equity"].groupby(["fund_key", "month", "sec_key"])["weight_nav"].agg(math.fsum)
    out: dict[tuple[str, str], Weights] = {}
    for (f, m, k), w in eq.items():
        out.setdefault((f, m), {})[k] = w
    return {fm: core.renormalise(w)[0] for fm, w in out.items()}


def proxy_check(weights: dict[tuple[str, str], Weights], schemes: pd.DataFrame) -> pd.DataFrame:
    """Active share between every two portfolios of the same index in every month both exist: the error that comes
    from using an index fund's holdings in place of the index."""
    rows = []
    for index_id in INDEX_NAME:
        s = schemes[schemes["index_id"] == index_id].sort_values("scheme_name")
        for (ka, na), (kb, nb) in itertools.combinations(zip(s["fund_key"], s["scheme_name"]), 2):
            for m in sorted(m for f, m in weights if f == ka and (kb, m) in weights):
                a, b = (core.renormalise(w, [k for k in w if not is_ordinary(k)])[0] for w in (weights[ka, m], weights[kb, m]))
                rows.append((index_id, na, nb, m, core.active_share(a, b)))
    return pd.DataFrame(rows, columns=PAIR_COLS)


def select_proxies(weights: dict[tuple[str, str], Weights], schemes: pd.DataFrame, pairs: pd.DataFrame) -> pd.DataFrame:
    """One row per index portfolio with its months, its mean distance to the others, and whether it is the proxy."""
    v1 = pd.read_csv(config.REFERENCE / "benchmark_proxy_selection.csv")
    v1_proxy = v1.loc[v1["selected_as_weight_proxy"], "fund_id"].iloc[0]
    s = schemes[schemes["index_id"].isin(INDEX_NAME)].copy()
    s["months"] = [sum(1 for f, _ in weights if f == k) for k in s["fund_key"]]
    s = s[s["months"] > 0]
    ends = pd.concat([pairs.rename(columns={c: "scheme_name"})[["scheme_name", "active_share_between"]]
                      for c in ("index_fund_a", "index_fund_b")])
    # rounded, so that rounding noise in the last digits can never decide a tie
    s["mean_active_share_to_others"] = s["scheme_name"].map(ends.groupby("scheme_name")["active_share_between"].mean()).round(9)
    s["selected"] = False
    for index_id, g in s.groupby("index_id"):
        best = g[g["v1_fund_id"] == v1_proxy] if index_id == "nifty100" else g[g["months"] == g["months"].max()].sort_values(
            ["mean_active_share_to_others", "scheme_name"])
        if best.empty:
            raise CoverageError(f"no portfolio on disk for {LABEL[index_id]}; add an index fund's monthly files")
        s.loc[best.index[0], "selected"] = True
    missing = [LABEL[i] for i in INDEX_NAME if i not in set(s["index_id"])]
    if missing:
        raise CoverageError(f"no index-fund portfolio on disk tracks {missing}; its categories have no benchmark")
    cols = ["index_id", "scheme_name", "amc_slug", "fund_key", "months", "mean_active_share_to_others", "selected"]
    return s[cols].sort_values(["index_id", "scheme_name"]).reset_index(drop=True)


def blend(parts: dict[str, Weights], shares: dict[str, float]) -> Weights:
    """Sum of share x component weight. A stock in two components gets both parts."""
    if abs(math.fsum(shares.values()) - 1) > 1e-12:
        raise CoverageError(f"composite shares add to {math.fsum(shares.values())}, expected 1")
    out: Weights = {}
    for index_id, share in shares.items():
        for k, w in parts[index_id].items():
            out[k] = out.get(k, 0.0) + share * w
    return out


def build(data: Portfolios, schemes: pd.DataFrame) -> tuple[dict[str, dict[str, Weights]], pd.DataFrame, pd.DataFrame]:
    """({benchmark_id: {month: weights}}, benchmark table, proxy_check table). Saves the proxy selection."""
    keys = set(schemes["fund_key"])
    weights = portfolio_weights(data.rows[data.rows["fund_key"].isin(keys)])
    derivs = data.rows[(data.rows["section"] == "derivative") & data.rows["fund_key"].isin(keys)]
    if len(derivs):
        raise CoverageError(f"index portfolios hold derivatives, so their equity is not the whole index: "
                            f"{sorted(set(derivs['fund_key']))}")
    pairs = proxy_check(weights, schemes)
    chosen = select_proxies(weights, schemes, pairs)
    chosen.drop(columns="fund_key").to_csv(SELECTION_CSV, index=False)
    proxy = chosen[chosen["selected"]].set_index("index_id")
    bench = {i: {m: w for (f, m), w in sorted(weights.items()) if f == proxy.at[i, "fund_key"]} for i in INDEX_NAME}
    for b, shares in COMPOSITES.items():
        common = sorted(set.intersection(*(set(bench[i]) for i in shares)))
        bench[b] = {m: blend({i: bench[i][m] for i in shares}, shares) for m in common}
    rows = []
    for b, label in LABEL.items():
        if b in COMPOSITES:
            mix = " + ".join(f"{s:.0%} {LABEL[i]}" for i, s in COMPOSITES[b].items())
            source = "; ".join(f"{s:.0%} {proxy.at[i, 'scheme_name']}" for i, s in COMPOSITES[b].items())
            rule = (f"Built, not observed: {mix}. No index fund for this index is on disk. The real index is reset to these "
                    "weights every quarter; the drift between resets is not modelled.")
        else:
            n, source = int((chosen["index_id"] == b).sum()), proxy.at[b, "scheme_name"]
            rule = ("The version 1 proxy: the Nifty 100 index fund whose NAV followed the index most closely." if b == "nifty100"
                    else f"Of {n} index funds and ETFs on disk that track exactly this index, those with the most study months; "
                         "among them the one with the smallest average active share against the others.")
        cats = "; ".join(c for c in CATEGORY_ORDER if BENCHMARK_OF[c] == b)
        rows.append((b, label, cats, source, rule, len(bench[b]), len(bench[b][max(bench[b])])))
    return bench, pd.DataFrame(rows, columns=BENCHMARK_COLS), pairs
