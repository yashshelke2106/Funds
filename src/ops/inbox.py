"""File downloads by what is inside them:  python run_pipeline.py inbox [--dry-run] [--replace FILE]

Drop AMC files into data/inbox/ under any name. Each one is hashed and read; its contents say which fund house, study
fund and month it is; the build's own parser checks the units and that the equity rows add up to the file's own total.
Then it is copied to its folder. The name decides nothing.

  filed              copied to data/raw/portfolios/<amc>/<YYYY-MM>__<name> (TER export: data/raw/ter, TRI: data/raw/benchmark)
  duplicate          the same bytes are already filed
  conflict           a different file is filed for that fund and month: nothing is overwritten, the replace command is shown
  out_of_window      a good file, for a month this release does not use
  failed_validation  the right kind of file, but damaged, not month-end, or it does not add up
  not_recognised     nothing the study uses is inside

Originals that were filed or are duplicates move to data/inbox/_done/; the others stay. Every file gets one line in
data/raw/manifest.jsonl. A file is copied, the copy's hash is checked, and only then is the original moved, so stopping
at any point loses nothing.
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import zipfile
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from src import config
from src.ingest import benchmark, ter
from src.ingest.portfolio_common import read_grid
from src.ingest.portfolios import identify_scheme, split_blocks
from src.ingest.universe import slugify
from src.ops import filed, scope
from src.ops.inputs import sha256
from src.ops.runlog import now

DONE = "_done"
SYSTEM_FILES = {"desktop.ini", "thumbs.db"}
READS_AS = {".xlsx": (".xlsx", ".xlsm", ".xls"), ".xls": (".xls",), ".csv": (".csv",)}      # what read_grid accepts
MARKUP = (b"<!doctype", b"<html", b"<table", b"<?xml", b"<head", b"<style")


UNRESOLVED = {"conflict", "failed_validation", "not_finished"}     # a build would leave out what these files say


class Rejected(Exception):
    """This file is not filed. Carries the outcome and a reason a person can act on."""
    def __init__(self, outcome: str, reason: str):
        super().__init__(reason)
        self.outcome = outcome


def rel(p: Path) -> str:
    return p.relative_to(config.ROOT).as_posix()


# ---- what is this file? ------------------------------------------------------------------------------------------
def true_extension(path: Path) -> str:
    """'.xlsx', '.xls' or '.csv' from the first bytes. Everything else is refused with a hint."""
    with open(path, "rb") as fh:
        head = fh.read(4096)
    if not head:
        raise Rejected("failed_validation", "the file is empty: download it again")
    if head.startswith(b"PK\x03\x04"):
        if not zipfile.is_zipfile(path):
            raise Rejected("failed_validation", "the workbook is damaged or the download did not finish: download it again")
        if "xl/workbook.xml" in zipfile.ZipFile(path).namelist():
            return ".xlsx"
        raise Rejected("not_recognised", "a zip archive: extract it into data/inbox and run again")
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return ".xls"
    if head.startswith(b"%PDF"):
        raise Rejected("not_recognised", "a PDF: the study reads the Excel or CSV version")
    if head.lstrip(b"\xef\xbb\xbf \t\r\n").lower().startswith(MARKUP):
        raise Rejected("not_recognised", "a web page or XML file, not an Excel workbook: download the Excel file itself")
    if b"\x00" in head:
        raise Rejected("not_recognised", "not an Excel or CSV file")
    return ".csv"


def filed_name(original: str, ext: str, month: str) -> str:
    """'<YYYY-MM>__<original name>'. An extension the parser could not open gets the true one added (D-033: names may
    change, contents never)."""
    name = re.sub(r"^\d{4}-\d{2}__", "", Path(original).name)
    if Path(name).suffix.lower() not in READS_AS[ext]:
        name += ext
    return f"{month}__{name}"


def funds_named(grids: dict[str, list[list]]) -> set[str]:
    """Study funds named at the top of any sheet, or of any scheme block where one sheet holds them all (UTI)."""
    from src.ingest.parsers import uti
    idx = filed.study_funds()
    blocks = split_blocks(grids, uti.CONFIG.block_start)
    return {f for f, _ in (identify_scheme(g, idx) for g in blocks.values()) if f}


def examine_portfolio(copy: Path, ext: str, grids: dict, original: str, rec: dict) -> dict:
    sm = pd.read_csv(config.REFERENCE / "scheme_map.csv")
    needed = scope.needed_funds()
    amc_of = dict(zip(sm.fund_id, sm.amc)) | dict(zip(needed.fund_id, needed.amc))
    funds = funds_named(grids)
    if not funds:
        starts = [str(v)[:60] for row in next(iter(grids.values()), [])[:12] for v in row if isinstance(v, str) and v.strip()]
        raise Rejected("not_recognised", f"no study fund is named at the top of any sheet (it starts: {starts[:2]})")
    amcs = {amc_of[f] for f in funds}
    rec.update(funds=sorted(funds), amc=" / ".join(sorted(amcs)))
    if len(amcs) > 1:
        raise Rejected("not_recognised", f"it names funds of several fund houses ({rec['amc']}): not one AMC's portfolio")
    slug = slugify(rec["amc"])
    if not funds & set(needed.fund_id):
        why = "" if scope.has_parser(slug) else f": the project has no parser for {rec['amc']} yet"
        raise Rejected("not_recognised", f"this release needs no portfolio for {', '.join(sorted(funds))}{why}")
    try:
        found = filed.read(copy, slug)
    except Exception as e:                      # noqa: BLE001 - whatever the parser cannot read is not filed
        raise Rejected("failed_validation", f"the {slug} parser cannot read it: {e}") from e
    rec.update(funds=found["funds"], month=found["month"])
    if found["problems"]:
        raise Rejected("failed_validation", "; ".join(found["problems"]))
    if found["month"] not in scope.months():
        raise Rejected("out_of_window", f"it is for {found['month']}; release {config.RELEASE} uses "
                                        f"{scope.months()[0]} to {scope.months()[-1]}")
    have = filed.table(slug)
    clash = have[(have.month == found["month"]) & have.fund_id.isin(found["funds"])]
    return {"folder": config.RAW_PORTFOLIOS / slug, "name": filed_name(original, ext, found["month"]),
            "clashes": sorted(set(clash.path)), "contents": found}


def clashing(folder: Path, pattern: str, parse, combine, new: pd.DataFrame) -> list[Path]:
    """Filed exports that give a different value for something the new one also states."""
    out = []
    for p in sorted(folder.glob(pattern)):
        try:
            combine([parse(p), new])
        except RuntimeError:
            out.append(p)
    return out


def examine_ter(copy: Path, ext: str, original: str, rec: dict) -> dict:
    rec["amc"] = "AMFI (TER export)"
    if ext != ".xlsx":
        raise Rejected("failed_validation", "a TER table, but the build reads AMFI's .xlsx export only")
    try:
        t = ter.parse_ter_file(copy)
        funds = sorted(ter.map_codes(t, pd.read_csv(config.REFERENCE / "scheme_map.csv")).fund_id)
    except ter.TerFormatError as e:
        raise Rejected("failed_validation", str(e)) from e
    if not funds:
        raise Rejected("not_recognised", "a TER export, but no study fund is in it")
    first, last = min(t.ter_date), max(t.ter_date)
    rec.update(funds=funds, month=f"{first:%Y-%m}" if f"{first:%Y-%m}" == f"{last:%Y-%m}" else f"{first:%Y-%m}..{last:%Y-%m}")
    if last < config.WINDOW_START or first > config.WINDOW_END:
        raise Rejected("out_of_window", f"TER for {rec['month']}; release {config.RELEASE} ends {config.WINDOW_END}")
    name = filed_name(original, ext, f"{first:%Y-%m}")
    return {"folder": config.RAW_TER, "name": name if name.endswith(".xlsx") else f"{name}.xlsx",
            "clashes": clashing(config.RAW_TER, "*.xlsx", ter.parse_ter_file, ter.combine, t)}


def is_index_csv(grids: dict) -> bool:
    """niftyindices.com heads its files 'IndexName,Date,...' (total returns) or 'Index Name,Date,Open,...' (price)."""
    first = next(iter(next(iter(grids.values()), [])), [])
    return [str(c).replace(" ", "").lower() for c in first[:2]] == ["indexname", "date"]


def examine_index(copy: Path, header: list, rec: dict) -> dict:
    rec["amc"] = "NSE Indices"
    if header != benchmark.TRI_HEADER:
        raise Rejected("failed_validation", f"this is the price index ({', '.join(header[2:])}), which leaves out dividends: "
                                            "download the Total Returns Index instead (D-015)")
    try:
        t = benchmark.parse_tri_file(copy)
        benchmark.combine([t])
    except (benchmark.BenchmarkFormatError, ValueError) as e:
        raise Rejected("failed_validation", str(e).replace(copy.name, "the file")) from e
    first, last = min(t.date), max(t.date)
    rec.update(funds=[benchmark.INDEX_NAME], month=f"{first}..{last}")
    if last < config.NAV_START or first > config.WINDOW_END:
        raise Rejected("out_of_window", f"TRI for {rec['month']}; release {config.RELEASE} uses "
                                        f"{config.NAV_START} to {config.WINDOW_END}")
    return {"folder": config.RAW_BENCHMARK, "name": f"{benchmark.INDEX_NAME}_Historical_TR_{first:%d%m%Y}to{last:%d%m%Y}.csv",
            "clashes": clashing(config.RAW_BENCHMARK, "*.csv", benchmark.parse_tri_file, benchmark.combine, t)}


def examine(path: Path, rec: dict) -> dict:
    """Recognise and check one file on a temporary copy, noting in `rec` what it turns out to be."""
    ext = true_extension(path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        copy = Path(tmp) / f"download{ext}"     # a neutral name, so the parser cannot be led by the original one
        shutil.copyfile(path, copy)
        try:
            grids = read_grid(copy)
        except Exception as e:                  # noqa: BLE001 - damaged files fail in many ways
            raise Rejected("failed_validation", f"cannot be opened (damaged or password-protected): {e}") from e
        first = next(iter(grids.values()), [])
        if ext == ".csv" and is_index_csv(grids):
            return examine_index(copy, first[0], rec)
        if first and first[0][:5] == ter.ID_COLS:
            return examine_ter(copy, ext, path.name, rec)
        return examine_portfolio(copy, ext, grids, path.name, rec)


# ---- moving files without losing any ------------------------------------------------------------------------------
def free_name(p: Path) -> Path:
    """p, or 'name (2).xlsx', 'name (3).xlsx' ... when that name is taken. Nothing is ever overwritten."""
    q, n = p, 2
    while q.exists():
        q, n = p.with_name(f"{p.stem} ({n}){p.suffix}"), n + 1
    return q


def copy_checked(src: Path, dst: Path, sha: str) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(f".{dst.name}.part")   # the build skips names that start with a dot
    shutil.copyfile(src, part)
    if sha256(part) != sha:
        part.unlink()
        raise OSError(f"the copy of {src.name} does not match the original; nothing was changed")
    part.replace(dst)


def filed_twin(path: Path, sha: str) -> Path | None:
    size = path.stat().st_size
    for folder in (config.RAW_PORTFOLIOS, config.RAW_TER, config.RAW_BENCHMARK):
        for p in folder.rglob("*"):
            if p.is_file() and p.stat().st_size == size and sha256(p) == sha:
                return p
    return None


def archive(old: Path) -> str:
    """Move a filed file to data/raw/_archive/, which the build never reads (D-033)."""
    stamp = f"replaced_{datetime.now().astimezone():%Y%m%d-%H%M%S}"
    dst = config.RAW_ARCHIVE / old.parent.relative_to(config.RAW) / stamp / old.name
    copy_checked(old, dst, sha256(old))
    try:
        old.unlink()
    except OSError:
        dst.unlink()
        raise
    return rel(dst)


def archive_all(clashes: list[Path], new: Path) -> list[tuple[Path, str]]:
    """Archive every file that `new` replaces, or none: Windows does not let go of a workbook that is open in Excel, and with
    the old and the new file both in place the next build would find two portfolios for one month."""
    done: list[tuple[Path, str]] = []
    try:
        for p in clashes:
            done.append((p, archive(p)))
    except OSError:
        new.unlink(missing_ok=True)
        for p, where in done:
            copy_checked(config.ROOT / where, p, sha256(config.ROOT / where))
        raise
    return done


# ---- one file at a time -------------------------------------------------------------------------------------------
def replace_command(name: str) -> str:
    quoted = name.replace("'", "''")            # PowerShell: single quotes, doubled inside
    return f"python run_pipeline.py --release {config.RELEASE} inbox --replace '{quoted}'"


def refuse_partial_replace(clashes: list[Path], funds: list[str]) -> None:
    """An AMC-wide workbook can supply several study funds; replacing it must not lose any of them."""
    have = filed.table(clashes[0].parent.name)
    lost = set(have.fund_id[have.path.isin(clashes)].dropna()) - set(funds)
    if lost:
        raise Rejected("conflict", f"not replaced: the filed file also supplies {', '.join(sorted(lost))}, this one does not")


def handle(path: Path, *, dry_run: bool = False, replace: bool = False, batch: dict | None = None) -> dict:
    """Decide and carry out what happens to one file. `batch` holds what a dry run would already have filed."""
    batch = {} if batch is None else batch
    name = path.relative_to(config.INBOX).as_posix()
    rec: dict[str, Any] = {"time": now(), "release": config.RELEASE, "original_name": name, "sha256": sha256(path),
           "bytes": path.stat().st_size, "outcome": None, "reason": None, "filed_path": None, "amc": None, "funds": [],
           "month": None}
    try:
        twin = batch.get(rec["sha256"]) or filed_twin(path, rec["sha256"])
        if twin:
            raise Rejected("duplicate", f"the same file is already filed as {rel(twin)}")
        plan = examine(path, rec)
        claims = {(f, rec["month"]) for f in rec["funds"]} if "contents" in plan else set()     # portfolios only
        clashes = plan["clashes"] + [p for k, p in batch.items() if k in claims]
        if clashes and not replace:
            raise Rejected("conflict", f"a different file is filed: {', '.join(rel(p) for p in clashes)}. "
                                       f"To archive it and use this one: {replace_command(name)}")
        if clashes and "contents" in plan:
            refuse_partial_replace(clashes, rec["funds"])
        target = free_name(plan["folder"] / plan["name"])
        rec.update(outcome="filed", filed_path=rel(target), reason=f"{', '.join(rec['funds'])} {rec['month']}")
        if dry_run:
            batch |= {rec["sha256"]: target} | dict.fromkeys(claims, target)
        else:
            copy_checked(path, target, rec["sha256"])
            if clashes:
                rec["reason"] += "; replaced " + ", ".join(f"{rel(p)} (now {a})" for p, a in archive_all(clashes, target))
            if "contents" in plan:
                filed.save_cache(filed.load_cache() | {f"{target.parent.name}/{rec['sha256']}": plan["contents"]})
    except Rejected as e:
        rec.update(outcome=e.outcome, reason=str(e))
    if not dry_run:
        if rec["outcome"] in ("filed", "duplicate"):
            rec["reason"] += move_to_done(path)
        with open(config.RAW_MANIFEST, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def move_to_done(path: Path) -> str:
    target = free_name(config.INBOX / DONE / path.relative_to(config.INBOX))
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.replace(target)
    except OSError:                             # Windows locks a workbook that is open in Excel
        return "; the original is still in data/inbox because another program has it open"
    return ""


def waiting() -> list[Path]:
    """Files in the inbox, including extracted folders; not _done, hidden files or Excel's lock files."""
    return sorted(p for p in config.INBOX.rglob("*") if p.is_file() and DONE not in p.relative_to(config.INBOX).parts
                  and not p.name.startswith((".", "~$")) and p.name.lower() not in SYSTEM_FILES)


def named(name: str) -> list[Path]:
    """The waiting file the user means: its name in the inbox, or any path that leads to it."""
    return [p for p in waiting() if p in (config.INBOX / name, Path(name).resolve())]


def run(dry_run: bool = False, replace: str | None = None) -> int:
    """Returns 1 if any file still needs a decision from you."""
    if replace and not named(replace):
        print(f"there is no file {replace!r} waiting in data/inbox")
        return 1
    return 0 if set(process(dry_run, replace)) <= {"filed", "duplicate"} else 1


def process(dry_run: bool = False, replace: str | None = None) -> Counter:
    """Handle every waiting file and count the outcomes."""
    todo = named(replace) if replace else waiting()
    if not todo:
        print("data/inbox is empty")
        return Counter()
    print(f"inbox: {len(todo)} file(s), release {config.RELEASE}" + (" (dry run: nothing is changed)" if dry_run else ""))
    batch: dict = {}
    counts: Counter = Counter()
    for p in todo:
        try:
            r = handle(p, dry_run=dry_run, replace=bool(replace), batch=batch)
        except OSError as e:                    # Windows does not let go of a workbook that is open in Excel
            r = {"outcome": "not_finished", "original_name": p.relative_to(config.INBOX).as_posix(),
                 "reason": f"{e}. Close the file if a program has it open, then run this command again"}
        counts[r["outcome"]] += 1
        to = f" -> {r['filed_path']}" if r["outcome"] == "filed" else ""
        print(f"  {r['outcome']:<17} {r['original_name']}{to}\n{'':20}{r['reason']}", flush=True)
    print("inbox: " + ", ".join(f"{n} {k}" for k, n in sorted(counts.items())))
    return counts
