"""What a portfolio file holds, read from its contents with the build's own parser: month, study funds, problems.

Used for incoming downloads (inbox) and for the files already under data/raw/portfolios (status, gates), so "a good
file" means the same thing everywhere. Reading every filed workbook takes about a minute, so answers are kept in
data/ops/filed_index.json by content hash and thrown away when the parsers or the study's fund list change. That file is
only a cache: delete it at any time.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path

import pandas as pd

from src import config
from src.ingest.portfolios import parse_file, scheme_index
from src.ops.inputs import sha256
from src.ops.runlog import write_json
from src.ops.scope import PARSERS
from src.quality.holdings_checks import RECON_TOL_LAKH, check_holdings

CACHE = "filed_index.json"
MONTH_END_DAY = 25      # a month-end portfolio is never dated earlier (D-045); the 15th is a fortnightly file
COLS = ["path", "amc_slug", "month", "fund_id", "problems"]


def study_funds() -> dict[str, str]:
    """{normalised scheme name: fund_id} for the study's funds and the reference ETFs."""
    sm = pd.read_csv(config.REFERENCE / "scheme_map.csv")
    ref = pd.read_csv(config.REFERENCE / "reference_portfolios.csv")
    return scheme_index(pd.concat([sm[["fund_id", "scheme_name"]], ref[["fund_id", "scheme_name"]]]))


def summarise(holdings: pd.DataFrame, meta: pd.DataFrame) -> dict[str, dict]:
    """{source_file: {month, funds, problems}} for one parsed file or for a whole build."""
    issues, _ = check_holdings(holdings, meta)
    failed = issues[issues.severity == "fail"].groupby(["fund_id", "month"]).check.unique()
    out = {}
    for name, g in meta.groupby("source_file"):
        problems = []
        if g.month.nunique() > 1:
            problems.append(f"its sheets are for different months: {', '.join(sorted(g.month.unique()))}")
        for r in g.itertuples():
            gap = r.equity_mv_sum_lakh - r.reported_equity_total_lakh if pd.notna(r.reported_equity_total_lakh) else None
            if gap is None:
                problems.append(f"{r.fund_id}: the file states no equity total to check against")
            elif abs(gap) > RECON_TOL_LAKH:
                problems.append(f"{r.fund_id}: equity rows differ from the file's own total by Rs {gap:,.2f} lakh")
            if r.as_of.day < MONTH_END_DAY:
                problems.append(f"{r.fund_id}: dated {r.as_of}, which is not a month-end portfolio")
            problems += [f"{r.fund_id}: {c}" for c in failed.get((r.fund_id, r.month), [])]
        out[name] = {"month": g.month.max(), "funds": sorted(g.fund_id), "problems": problems}
    return out


def read(path: Path, amc_slug: str) -> dict:
    """Parse one file exactly as the build does. Raises the parser's own error if it does not fit the layout."""
    frames, metas, _ = parse_file(path, amc_slug, study_funds())
    if not metas:
        return {"month": None, "funds": [], "problems": ["no study fund is named in it"]}
    return summarise(pd.concat(frames, ignore_index=True), pd.DataFrame(metas)).popitem()[1]


# ---- the cache ---------------------------------------------------------------------------------------------------
def signature() -> str:
    """Changes when anything that decides how a file is read changes."""
    ingest = PARSERS.parent
    files = [ingest / "portfolio_common.py", ingest / "portfolios.py", *sorted(PARSERS.glob("*.py")), Path(__file__),
             config.REFERENCE / "placeholder_isins.csv", config.REFERENCE / "derivative_exposure_exceptions.csv"]
    h = hashlib.sha256(json.dumps(study_funds(), sort_keys=True).encode("utf-8"))
    for p in files:
        h.update(p.read_bytes())
    return h.hexdigest()


def load_cache() -> dict[str, dict]:
    p = config.OPS / CACHE
    old = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return old["files"] if old.get("signature") == signature() else {}


def save_cache(known: dict[str, dict]) -> None:
    write_json(config.OPS / CACHE, {"signature": signature(), "files": known})


def remember_build() -> None:
    """The portfolios step has just parsed every file: keep its answers, so nothing reads those files again."""
    meta = pd.read_parquet(config.INTERIM / "portfolio_meta.parquet")
    found = summarise(pd.read_parquet(config.INTERIM / "holdings.parquet"), meta)
    save_cache(load_cache() | {f"{name.split('/')[0]}/{sha256(config.RAW_PORTFOLIOS / name)}": c for name, c in found.items()})


# ---- the filed files ---------------------------------------------------------------------------------------------
def files(amc_slug: str | None = None) -> Iterator[Path]:
    """The files the build reads: top level of each AMC folder, no hidden or lock files (D-033)."""
    for folder in sorted(p for p in config.RAW_PORTFOLIOS.iterdir() if p.is_dir() and amc_slug in (None, p.name)):
        yield from sorted(f for f in folder.iterdir() if f.is_file() and not f.name.startswith((".", "~$")))


def table(amc_slug: str | None = None) -> pd.DataFrame:
    """One row per filed file and study fund in it. A file that cannot be read has a row with the reason."""
    known, rows = load_cache(), []
    size = len(known)
    todo = [(f, f"{f.parent.name}/{sha256(f)}") for f in files(amc_slug)]
    if new := sum(key not in known for _, key in todo):
        print(f"reading {new} filed portfolio file(s) for the first time ...", flush=True)
    for f, key in todo:
        if key not in known:
            try:
                known[key] = read(f, f.parent.name)
            except Exception as e:              # noqa: BLE001 - any unreadable file is reported, none stops the list
                rows.append((f, f.parent.name, None, None, [f"cannot be read: {e}"]))
                continue
        c = known[key]
        rows += [(f, f.parent.name, c["month"], fund, c["problems"]) for fund in c["funds"] or [None]]
    if len(known) > size:
        save_cache(known)
    return pd.DataFrame(rows, columns=COLS)
