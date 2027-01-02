"""Coverage universe: every live open-ended scheme in AMFI's 11 diversified-equity categories (DECISIONS D-069, D-070).

Source: the pinned NAVAll snapshot (D-046), the same file V1's large-cap universe comes from. Sectoral, thematic, ETF
and fund-of-fund schemes sit in other AMFI categories and never enter. Two kinds of scheme are inside the 11 categories
and are still left out, with a reason: index funds (an ELSS index fund exists) and schemes whose last NAV is stale.

Sheets are matched to schemes on a compact key of the name, because workbooks and AMFI space the same name differently
('DSP Mid Cap Fund' / 'DSP Midcap Fund', 'SBI Smallcap Fund' / 'SBI SMALL CAP FUND', '&' / 'and'). The key drops only
case, spaces, punctuation and bracketed notes. It is safe because it is checked: within one AMC, a universe key must
belong to exactly one AMFI scheme name across ALL of that AMC's schemes, not just the equity ones.
"""
from __future__ import annotations

import re

import pandas as pd

from src import config
from src.export.powerbi import fund_label
from src.ingest.amfi import navall_snapshot, parse_amfi_text
from src.ingest.portfolios import TITLE_ALIASES as ALIASES
from src.ingest.universe import STALE_NAV_DAYS, slugify

EQUITY_PREFIX = "Open Ended Schemes | Equity Scheme - "
CATEGORIES = {                                       # AMFI's name -> the label used in every output
    "Large Cap Fund": "Large Cap", "Large & Mid Cap Fund": "Large & Mid Cap", "Mid Cap Fund": "Mid Cap",
    "Small Cap Fund": "Small Cap", "Flexi Cap Fund": "Flexi Cap", "Multi Cap Fund": "Multi Cap",
    "Focused Fund": "Focused", "Value Fund": "Value", "Contra Fund": "Contra", "Dividend Yield Fund": "Dividend Yield",
    "ELSS": "ELSS", "ELSS- Tax Saver Fund": "ELSS"}  # AMFI spells the ELSS category two ways
CATEGORY_ORDER = tuple(dict.fromkeys(CATEGORIES.values()))
BENCHMARK_OF = {
    "Large Cap": "nifty100", "Large & Mid Cap": "nifty_largemidcap250", "Mid Cap": "nifty_midcap150",
    "Small Cap": "nifty_smallcap250", "Multi Cap": "nifty500_multicap_50_25_25", "Flexi Cap": "nifty500",
    "Focused": "nifty500", "Value": "nifty500", "Contra": "nifty500", "Dividend Yield": "nifty500", "ELSS": "nifty500"}
INDEX_SCHEME_RE = re.compile(r"\b(index|nifty\s*\d*|sensex|etf|fof|funds? of funds?)\b", re.I)
CAP_WORD_RE = re.compile(r"\b(large|mid|small|multi|flexi)[\s-]*cap\b")
UNIVERSE_CSV = config.REFERENCE / "coverage_universe.csv"
UNIVERSE_COLS = ["fund_key", "v1_fund_id", "amc", "amc_slug", "scheme_name", "label", "category", "benchmark_id",
                 "in_universe", "reason"]


class CoverageError(RuntimeError):
    """An input breaks a coverage rule. The message says which one and what to do."""


def strip_notes(name: str) -> str:
    """Drop bracketed notes, nested ones and those that run over a line break
    ('Nippon India Flexi Cap Fund (An open ended ... large cap,\\nmid cap)')."""
    s, prev = str(name), None
    while prev != s:
        prev, s = s, re.sub(r"\([^()]*\)", " ", s)
    return s


def title_key(text: str) -> str:
    """'SCHEME: UTI - Mid Cap Fund' -> 'utimidcapfund'. The prefixes are UTI's and Kotak's (D-039, D-040)."""
    s = re.sub(r"^\s*scheme\s*:\s*", "", str(text), flags=re.I)
    m = re.match(r"^\s*portfolio of\s+(.+?)\s+as on\b", s, flags=re.I)
    return re.sub(r"[^a-z0-9]+", "", strip_notes(m.group(1) if m else s).lower().replace("&", " and "))


def fund_key(scheme_name: str) -> str:
    """Stable slug. 'SBI LARGE & MIDCAP FUND' -> 'sbi_large_and_mid_cap_fund', so an AMFI respelling keeps the key."""
    s = CAP_WORD_RE.sub(r"\1 cap", strip_notes(scheme_name).lower().replace("&", " and "))
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_")


def build_universe(navall: pd.DataFrame, v1_scheme_map: pd.DataFrame) -> pd.DataFrame:
    """One row per scheme in the 11 categories. `in_universe` is False for index and dead schemes, with the reason."""
    x = navall[navall["category"].str.startswith(EQUITY_PREFIX)].copy()
    x["category"] = x["category"].str[len(EQUITY_PREFIX):].map(CATEGORIES)
    x = x[x["category"].notna()]
    if x["amc"].isna().any():
        raise CoverageError(f"AMFI rows without an AMC: {x.loc[x.amc.isna(), 'scheme_name'].unique().tolist()}")
    u = x.groupby(["amc", "scheme_name", "category"], sort=True)["nav_date"].max().reset_index()
    file_date = max(navall["nav_date"])
    u["amc_slug"] = u["amc"].map(slugify)
    u["fund_key"] = u["scheme_name"].map(fund_key)
    u["label"] = u["scheme_name"].map(lambda n: fund_label(strip_notes(n)).rstrip(" ."))
    u["benchmark_id"] = u["category"].map(BENCHMARK_OF)
    v1 = v1_scheme_map[v1_scheme_map["role"] == "active"]
    ids = dict(zip(zip(v1["amc"], v1["scheme_name"]), v1["fund_id"]))
    u["v1_fund_id"] = [ids.get((a, s), "") for a, s in zip(u["amc"], u["scheme_name"])]
    u["reason"] = ""
    is_index = u["scheme_name"].map(lambda n: bool(INDEX_SCHEME_RE.search(n)))
    stale = u["nav_date"].map(lambda d: (file_date - d).days > STALE_NAV_DAYS)
    u.loc[is_index, "reason"] = "index scheme, not an active fund"
    u.loc[stale, "reason"] = [f"no NAV since {d}: merged or wound up" for d in u.loc[stale, "nav_date"]]
    u["in_universe"] = u["reason"] == ""
    live = u[u["in_universe"]]
    if live["fund_key"].duplicated().any():
        raise CoverageError(f"fund_key collision: {live.loc[live.fund_key.duplicated(keep=False), 'scheme_name'].tolist()}")
    return u[UNIVERSE_COLS].reset_index(drop=True)


def check_title_keys(universe: pd.DataFrame, navall: pd.DataFrame) -> None:
    """Within an AMC, a universe title key must name exactly one AMFI scheme, counting every category."""
    a = navall[navall["amc"].notna()][["amc", "scheme_name"]].drop_duplicates()
    names: dict[tuple[str, str], set[str]] = {}
    for amc, name in zip(a["amc"], a["scheme_name"]):
        names.setdefault((amc, title_key(name)), set()).add(re.sub(r"\s+", " ", name).strip())
    bad = {k: sorted(v) for k, v in names.items() if len(v) > 1}
    hit = [(r.scheme_name, bad[(r.amc, title_key(r.scheme_name))]) for r in universe[universe.in_universe].itertuples()
           if (r.amc, title_key(r.scheme_name)) in bad]
    if hit:
        raise CoverageError(f"title key is ambiguous within its AMC, so a sheet could be filed under the wrong scheme: {hit}")


def title_index(universe: pd.DataFrame, amc_slug: str, aliases: pd.DataFrame | None = None) -> dict[str, str]:
    """{title key: fund_key} for one AMC's sheets. Aliases cover a sheet title AMFI does not use, each with evidence."""
    u = universe[(universe["amc_slug"] == amc_slug) & universe["in_universe"]]
    idx = {title_key(r.scheme_name): r.fund_key for r in u.itertuples()}
    if len(idx) != len(u):
        raise CoverageError(f"{amc_slug}: two schemes share a title key")
    by_name = dict(zip(u["scheme_name"], u["fund_key"]))
    for r in (aliases[aliases["amc_slug"] == amc_slug].itertuples() if aliases is not None else ()):
        k = title_key(r.title)
        if r.scheme_name not in by_name:
            raise CoverageError(f"{ALIASES.name}: '{r.scheme_name}' is not a live {amc_slug} scheme; fix or remove the row")
        if idx.get(k, by_name[r.scheme_name]) != by_name[r.scheme_name]:
            raise CoverageError(f"{ALIASES.name}: title '{r.title}' already belongs to {idx[k]}")
        idx[k] = by_name[r.scheme_name]
    return idx


def load_aliases() -> pd.DataFrame:
    return pd.read_csv(ALIASES, dtype=str)


def run() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Build, check and save the universe. Returns (universe, every AMFI scheme: used to find index funds)."""
    navall = parse_amfi_text(navall_snapshot().read_text(encoding="utf-8"), "navall")
    u = build_universe(navall, pd.read_csv(config.REFERENCE / "scheme_map.csv"))
    check_title_keys(u, navall)
    u.to_csv(UNIVERSE_CSV, index=False)
    return u, navall
