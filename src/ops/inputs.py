"""data/ops/inputs_manifest.json: the sha256 of every file the build read.

Two builds with the same combined hash read the same bytes. The gates hash the files again before publishing: a file that
changed or arrived after the build means the outputs on disk no longer match their inputs.

Listed: the release file, data/reference/*.csv, and the raw files of the release window (both AMFI snapshots, NAV history,
TRI, the portfolio files that supplied a month in the window, TER pages and exports, average AUM). Files of other months
stay out, so the hash of a release does not change when the next month is added.
combined_sha256 = sha256 of the lines "<sha256>  <path>" sorted by path.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pandas as pd

from src import config
from src.ops.runlog import now, write_json

MANIFEST = "inputs_manifest.json"
NOT_READ = {"download_checklist.csv"}       # written by the checklist step; no step reads it


def sha256(path: Path) -> str:
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def ter_pages(scheme_map: pd.DataFrame) -> list[Path]:
    """The cached TER pages of the window, found with the fetch's own plan (D-051)."""
    from src.ingest import ter_api
    mf_list = config.RAW_TER_API / "populate-mf.json"
    ids = ter_api.resolve_amcs(scheme_map.amc, json.loads(mf_list.read_text(encoding="utf-8")))
    folders = [config.RAW_TER_API / f"mf_{mf}" / month / f"cat_{cat}"
               for mf, month, cat in ter_api.plan_requests(scheme_map, ids, ter_api.window_months())]
    return [mf_list] + [p for d in folders for p in sorted(d.glob("p*.json"))]


def input_files() -> list[tuple[str, Path]]:
    """(kind, path) of everything the build of this release reads."""
    sm = pd.read_csv(config.REFERENCE / "scheme_map.csv")
    meta = pd.read_parquet(config.INTERIM / "portfolio_meta.parquet")
    out = [("release", config.RELEASE_FILE),
           ("amfi", config.RAW_AMFI / f"NAVAll_{config.NAVALL_SNAPSHOT_DATE}.txt"),
           ("amfi", config.RAW_AMFI / f"NAVHistory_{config.SURVIVORSHIP_SNAPSHOT_DATE}.txt"),
           ("aum", config.RAW / "aum" / "average-aum.xlsx")]
    out += [("reference", p) for p in config.REFERENCE.glob("*.csv") if p.name not in NOT_READ]
    out += [("nav", config.RAW_NAV / f"{c}.json") for c in set(sm.direct_code) | set(sm.regular_code)]
    out += [("benchmark", p) for p in config.RAW_BENCHMARK.glob("*.csv")]
    out += [("portfolio", config.RAW_PORTFOLIOS / f) for f in set(meta.source_file)]
    out += [("ter_excel", p) for p in config.RAW_TER.rglob("*.xlsx") if not p.name.startswith("~$")]
    out += [("ter_api", p) for p in ter_pages(sm)]
    return out


def build() -> dict:
    rows: list[dict[str, Any]] = [
        {"path": p.relative_to(config.ROOT).as_posix(), "sha256": sha256(p), "bytes": p.stat().st_size, "kind": k}
            for k, p in input_files()]
    rows.sort(key=lambda r: r["path"])
    lines = "".join(f"{r['sha256']}  {r['path']}\n" for r in rows)
    return {"release": config.RELEASE, "generated_at": now(), "n_files": len(rows),
            "combined_sha256": hashlib.sha256(lines.encode("utf-8")).hexdigest(), "files": rows}


def write() -> Path:
    return write_json(config.OPS / MANIFEST, build())


def changes_since_build() -> list[str]:
    """What differs between the files the last build read and the files on disk now. Empty means nothing."""
    old = json.loads((config.OPS / MANIFEST).read_text(encoding="utf-8"))
    was, is_ = ({f["path"]: f["sha256"] for f in m["files"]} for m in (old, build()))
    out = [f"input changed since the build: {p}" for p in sorted(was) if p in is_ and is_[p] != was[p]]
    out += [f"input gone since the build: {p}" for p in sorted(set(was) - set(is_))]
    return out + [f"input added since the build: {p}" for p in sorted(set(is_) - set(was))]
