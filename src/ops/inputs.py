"""data/ops/inputs_manifest.json: the sha256 of every file the build read, of every table it wrote, and of its code.

Two builds with the same combined hash read the same bytes. The gates hash everything again before publishing: a file that
changed or arrived after the build, an edited output table or edited code means that the outputs on disk no longer follow
from what is there. Raw files are also hashed before the first step, so one replaced while the build ran is noticed.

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
from src.codehash import code_sha256
from src.ops.runlog import now, write_json

MANIFEST = "inputs_manifest.json"
NOT_READ = {"download_checklist.csv"}       # written by the checklist step; no step reads it
DOWNLOADED = {"nav", "ter_api", "amfi"}     # an online build fetches these itself
OUTPUTS = ("interim/*.parquet", "quality/*.csv", "metrics/*.csv", "analysis/*.csv", "coverage/*.csv", "coverage/*.parquet",
           "warehouse.duckdb")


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


def rel(p: Path) -> str:
    return p.relative_to(config.ROOT).as_posix()


def raw_hashes() -> dict[str, str]:
    """{path: sha256} of every raw file, taken before the first step runs."""
    return {rel(p): sha256(p) for p in config.RAW.rglob("*") if p.is_file() and config.RAW_ARCHIVE not in p.parents}


def output_hashes() -> dict[str, str]:
    return {rel(p): sha256(p) for pattern in OUTPUTS for p in sorted(config.DATA.glob(pattern))}


def build() -> dict:
    rows: list[dict[str, Any]] = [
        {"path": rel(p), "sha256": sha256(p), "bytes": p.stat().st_size, "kind": k} for k, p in input_files()]
    rows.sort(key=lambda r: r["path"])
    lines = "".join(f"{r['sha256']}  {r['path']}\n" for r in rows)
    return {"release": config.RELEASE, "generated_at": now(), "n_files": len(rows),
            "combined_sha256": hashlib.sha256(lines.encode("utf-8")).hexdigest(), "code_sha256": code_sha256(config.ROOT),
            "outputs": output_hashes(), "files": rows}


def write() -> Path:
    return write_json(config.OPS / MANIFEST, build())


def finish(before: dict[str, str], code: str, offline: bool) -> int:
    """Record a complete build. `before` and `code` are the hashes taken when it started: if something moved while it ran,
    the outputs belong to neither state, and the build counts as failed."""
    now_ = json.loads(write().read_text(encoding="utf-8"))
    raw = rel(config.RAW) + "/"
    moved = [f["path"] for f in now_["files"] if f["path"].startswith(raw) and (offline or f["kind"] not in DOWNLOADED)
             and before.get(f["path"]) != f["sha256"]]
    moved += ["the code"] if now_["code_sha256"] != code else []
    for p in moved:
        print(f"changed while the build was running: {p}")
    if moved:
        print("run the build again")
    return 1 if moved else 0


def changes_since_build() -> list[str]:
    """What differs between the last build and the disk now: files it read, tables it wrote, its code. Empty means nothing."""
    old, new = json.loads((config.OPS / MANIFEST).read_text(encoding="utf-8")), build()
    out = ["the calculation code changed since the build"] if old["code_sha256"] != new["code_sha256"] else []
    for what, hashes in (("input", lambda m: {f["path"]: f["sha256"] for f in m["files"]}), ("output", lambda m: m["outputs"])):
        was, is_ = hashes(old), hashes(new)
        out += [f"{what} changed since the build: {p}" for p in sorted(was) if p in is_ and is_[p] != was[p]]
        out += [f"{what} gone since the build: {p}" for p in sorted(set(was) - set(is_))]
        out += [f"{what} added since the build: {p}" for p in sorted(set(is_) - set(was))]
    return out
