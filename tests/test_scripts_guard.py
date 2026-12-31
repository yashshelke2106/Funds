"""scripts/guard_licensed_data.py. Every refused file here is the accepted excerpt under another name, place or format, written to
a temporary folder; no other index value is typed in this file."""
import csv
import json
import shutil
import subprocess

import openpyxl
import pandas as pd
import pytest

from scripts import guard_licensed_data as g

FX = "tests/fixtures/"
TRI = g.ROOT / FX / "nifty100_tri_excerpt.csv"


@pytest.fixture(scope="module")
def rows():
    """The excerpt as (date, level)."""
    with open(TRI, encoding="utf-8", newline="") as fh:
        return [(r["Date"], float(r["Total Returns Index"])) for r in csv.DictReader(fh)]


@pytest.fixture
def put(tmp_path):
    def write(name, content):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
        return g.problem(name, tmp_path)
    return write


@pytest.mark.skipif(shutil.which("git") is None or not (g.ROOT / ".git").exists(), reason="not a git checkout")
def test_this_repository_is_clean(capsys):
    assert g.main([]) == 0, capsys.readouterr().out
    assert set(g.EXCEPTIONS) <= set(g.tracked())                                 # no exception for a file that is gone


def test_refused_by_place_whatever_is_inside(put):
    for name in ("data/raw/amfi/NAVAll_2026-09-24.txt", "data/interim/nav.parquet", "data/inbox/x.xlsx", "data/powerbi/dim_fund.csv",
                 "backup/warehouse.duckdb", "dashboard/Report.PBIX", "old.tgz"):
        assert put(name, "harmless"), name
    assert put("data/inbox/.gitignore", "*\n") is None
    assert put("data/reference/universe.csv", "fund_id,plan\na,1\n") is None


def test_index_download_is_refused_under_any_name(put):
    assert "total returns index" in put("notes/levels.txt", TRI.read_bytes())
    assert "open, high, low, close" in put("docs/p.csv", (g.ROOT / FX / "nifty100_pr_excerpt.csv").read_bytes())


def test_the_same_levels_in_other_formats_are_refused(put, rows, tmp_path):
    assert "'tri'" in put("a.csv", "date,tri\n" + "".join(f"{d},{v}\n" for d, v in rows))
    assert "'tri'" in put("a.md", "| date | TRI |\n|---|---:|\n" + "".join(f"| {d} | {v:,.2f} |\n" for d, v in rows))
    assert "'bench_ret'" in put("daily.csv", "date;fund_ret;bench_ret\n" + "".join(f"{d};0;{v}\n" for d, v in rows))
    assert "'tri'" in put("site/data/v1/x.json", json.dumps({"tri": [v for _, v in rows]}))
    pd.DataFrame(rows, columns=["date", "tri"]).to_parquet(tmp_path / "b.parquet")
    assert "'tri'" in g.problem("b.parquet", tmp_path)
    wb = openpyxl.Workbook()
    for r in [("IndexName", "Date", "Total Returns Index"), *(("NIFTY 100", *r) for r in rows)]:
        wb.active.append(r)
    wb.save(tmp_path / "c.xlsx")
    assert "'total returns index'" in g.problem("c.xlsx", tmp_path)
    wb = openpyxl.Workbook()                                      # this project's own export, saved from Excel
    for r in [("nav_date", "bench_ret"), *rows]:
        wb.active.append(r)
    wb.save(tmp_path / "d.xlsx")
    assert "'bench_ret'" in g.problem("d.xlsx", tmp_path)


def test_a_table_redirected_by_windows_powershell_is_read(put, rows):
    table = "date,tri\n" + "".join(f"{d},{v}\n" for d, v in rows)
    for encoding in ("utf-16", "utf-8-sig"):                      # PowerShell 5.1 writes UTF-16 with ">"
        assert "'tri'" in put("levels.txt", table.encode(encoding))
    assert "total returns index" in put("nse.csv", TRI.read_bytes().decode("utf-8-sig").encode("utf-16"))


def test_an_accepted_excerpt_must_stay_exactly_as_it_is(put):
    name = FX + TRI.name
    raw = TRI.read_bytes()
    assert put(name, raw) is None
    assert "has changed" in put(name, raw + raw.splitlines(keepends=True)[-1])


def test_names_without_numbers_and_long_period_figures_pass(put):
    assert put("q.sql", "SELECT date, tri,\n       lag(tri) OVER (ORDER BY date), 1\nFROM t\n") is None
    assert put("n.md", "Benchmark: Nifty 100 Total Returns Index, 24 months, date, tri.\n") is None
    assert put("r.csv", "fund_id,month_end,window,bench_return_ann,excess_ann\nx,2026-08-31,24m,0.02,0.01\n") is None


def test_file_arguments_and_exit_code(tmp_path, capsys):
    (tmp_path / "ok.md").write_text("fine", encoding="utf-8")
    shutil.copy(TRI, tmp_path / "levels.csv")
    assert g.main(["ok.md", "deleted.md"], tmp_path) == 0
    assert g.main(["ok.md", "levels.csv"], tmp_path) == 1
    out = capsys.readouterr().out
    assert "levels.csv: its column" in out and "git rm --cached" in out


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_a_forced_add_is_seen(tmp_path):
    (tmp_path / "data/raw").mkdir(parents=True)
    (tmp_path / "data/raw/x – y.csv").write_text("a", encoding="utf-8")
    for command in (["git", "init", "-q"], ["git", "add", "-f", "data"]):
        subprocess.run(command, cwd=tmp_path, check=True)
    assert g.tracked(tmp_path) == ["data/raw/x – y.csv"] and g.main([], tmp_path) == 1
