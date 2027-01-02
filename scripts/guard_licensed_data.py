"""Keep licensed index data and raw downloads out of this public repository.

    python scripts/guard_licensed_data.py              every tracked file (CI)
    python scripts/guard_licensed_data.py FILE ...     the files of one commit (pre-commit)

The Nifty indices are NSE Indices' licensed data. This project may compute with index levels; it may not pass on the levels,
the daily returns, or anything they can be rebuilt from. Figures derived over a year or more (excess return, tracking error)
are fine. .gitignore keeps the usual places out; this also catches a forced add, a copy under another name and an export.
Standard library only. Two rules:

  place    folders and file types that hold downloads or index data, whatever the file looks like
  content  a table, JSON file, workbook or Parquet file with a column of index levels, index prices or daily index returns

EXCEPTIONS are the excerpts the tests need. Each is tied to its exact content, so an excerpt cannot grow unnoticed.
Exit code 1 and one line per file when something is refused.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import zipfile
from itertools import pairwise
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PLACES = {
    "data/raw/": "downloads from AMFI, the fund houses and NSE Indices",
    "data/inbox/": "downloads that are not filed yet",
    "data/interim/": "holds the daily index levels (benchmark_tri.parquet)",
    "data/powerbi/": "holds daily index returns (fact_daily.csv)",
}
SUFFIXES = {
    ".duckdb": "the warehouse holds the daily index levels",
    ".pbix": "a Power BI file contains the tables it was built from, daily index returns included",
    **dict.fromkeys((".zip", ".gz", ".tgz", ".7z", ".rar"), "what is inside an archive cannot be checked"),
}
# Column names in niftyindices.com files and in this project's own tables.
INDEX_COLUMNS = {"total returns index", "tri", "bench_ret", "excess_ret", "bench_growth_100"}
PRICE_COLUMNS = {"open", "high", "low", "close"}

EXCEPTIONS = {
    # path: (sha256, what it exposes and why it is here)
    "tests/fixtures/nifty100_tri_excerpt.csv": (
        "df42e2a5cd6977667f01134c42ceb636378dd2197659dc7d1176de69b844c6d9",
        "8 daily index levels: the reader is tested on the real file's own header, order and quoting"),
    "tests/fixtures/nifty100_pr_excerpt.csv": (
        "9548e33cf700dce5187186b5a5d9d83da06c67fb57753106ff3f675466717f19",
        "2 days of index prices: proves that the price index is refused in place of the total return index"),
    "tests/fixtures/warehouse/interim/benchmark_tri.parquet": (
        "375926bbb85a307ef55b5d4cd26fd19f7e132f661162a538150e808ee6c190cb",
        "10 daily index levels: the warehouse tests need index and NAV days that match, with a holiday between them"),
}


def _number(cell: str) -> bool:
    try:
        float(cell.replace(",", ""))
    except ValueError:
        return False
    return True


def _cells(line: str, sep: str) -> list[str]:
    return [c.strip().strip('"').strip().lower() for c in line.split(sep)]


def index_table(text: str) -> str | None:
    """The offending column of a text table: a header cell that names index data with a number under it. Code and prose that
    only mention the names have no number there."""
    lines = [s for s in text.splitlines() if s.strip() and not re.fullmatch(r"[\s|:+-]+", s)]       # drops |---|---|
    for head, row in pairwise(lines):
        for sep in (",", ";", "\t", "|"):
            names, values = _cells(head, sep), _cells(row, sep)
            if len(names) == 1 or len(names) != len(values):
                continue
            filled = {n for n, v in zip(names, values, strict=True) if _number(v)}
            if hit := filled & INDEX_COLUMNS:
                return sorted(hit)[0]
            if filled >= PRICE_COLUMNS:
                return "open, high, low, close"
    return None


def _workbook_strings(path: Path) -> set[str]:
    with zipfile.ZipFile(path) as z:
        xml = b"\n".join(z.read(n) for n in z.namelist() if n.startswith("xl/") and n.endswith(".xml"))
    return {t.decode("utf-8", "replace").strip().lower() for t in re.findall(rb"<t[^>]*>([^<]*)</t>", xml)}


def _parquet_footer(raw: bytes) -> bytes:
    """The part of a Parquet file that names its columns. The file ends: footer, its length in 4 bytes, PAR1."""
    return raw[-8 - int.from_bytes(raw[-8:-4], "little"):-8]


def content_problem(path: Path) -> str | None:
    raw = path.read_bytes()
    if raw[-4:] == b"PAR1":
        footer = _parquet_footer(raw)              # each name is stored after its own length
        hit = next((c for c in sorted(INDEX_COLUMNS) if bytes([len(c)]) + c.encode() in footer), None)
        return hit and f"its column {hit!r} holds index data"
    if zipfile.is_zipfile(path):
        # Whole cells only: fund houses' workbooks name index variants inside longer texts.
        cells = sorted(_workbook_strings(path) & INDEX_COLUMNS)
        return f"a workbook with a cell {cells[0]!r}, the name of a column of index data" if cells else None
    try:
        # Windows PowerShell 5.1 writes UTF-16 when a command is redirected with ">"
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        return None                                # images, PDF, old .xls
    # Not in Python: tests there build such rows by hand from made-up numbers (D-008).
    if path.suffix != ".py" and (m := re.search(r'"(tri|bench_ret|excess_ret|bench_growth_100)"\s*:\s*[\[\-\d]', text)):
        return f"its key {m[1]!r} holds index data"
    column = index_table(text)
    return column and f"its column {column!r} holds index data"


def problem(name: str, root: Path = ROOT) -> str | None:
    """Why this file may not be committed, or None. `name` is relative to the repository, with forward slashes."""
    path = root / name
    if name in EXCEPTIONS:
        if hashlib.sha256(path.read_bytes()).hexdigest() == EXCEPTIONS[name][0]:
            return None
        return "this accepted excerpt has changed. Restore it, or accept the new one in scripts/guard_licensed_data.py"
    if path.name in (".gitignore", ".gitkeep"):
        return None
    for place, why in PLACES.items():
        if name.startswith(place):
            return f"{place} is never committed: {why}"
    return SUFFIXES.get(path.suffix.lower()) or content_problem(path)


def tracked(root: Path = ROOT) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True).stdout
    return [n for n in out.decode("utf-8").split("\0") if n]


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    given = sys.argv[1:] if argv is None else argv
    names = [Path(n).as_posix() for n in given] or tracked(root)
    names = [n for n in names if (root / n).is_file()]
    refused = [(n, why) for n in names if (why := problem(n, root))]
    if refused:
        print(f"{len(refused)} file(s) must not be in this public repository:")
        print("\n".join(f"  {n}: {why}" for n, why in refused))
        print("Unstage with `git rm --cached <file>`. If it was pushed already, it is still in the history: ask for help first.")
        return 1
    print(f"{len(names)} file(s) checked: no licensed data beyond the {len(EXCEPTIONS)} accepted test excerpts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
