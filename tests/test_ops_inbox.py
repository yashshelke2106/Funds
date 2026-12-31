"""The inbox on real AMC files (verbatim fixtures) under scrambled names, plus every way a file can be turned away.
Altered copies exist only in a temporary folder and only to prove that a bad file is refused (D-008)."""
import json
import re
import shutil
import zipfile
from datetime import date
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

from src import config
from src.ops import filed, inbox
from src.ops.inputs import sha256

FX = Path(__file__).parent / "fixtures"
SBI = next((FX / "portfolios" / "sbi").glob("*.csv"))          # Aug-2026, small and quick to parse
BANDHAN = {k: next((FX / "portfolios" / "bandhan").glob(f"*{k}*")) for k in ("Large Cap", "Nifty 100")}
# fixture folder/start of file name -> (AMC folder, month, study funds), read off the files by hand
EXPECTED = {
    "axis/Monthly": ("axis", "2026-08", ["axis_lc"]),
    "bandhan/Bandhan Large": ("bandhan", "2026-08", ["bandhan_lc"]),
    "bandhan/Bandhan Nifty": ("bandhan", "2026-08", ["bandhan_n100"]),
    "canara_robeco/LC": ("canara_robeco", "2025-09", ["canara_robeco_lc"]),
    "dsp/2026-03": ("dsp", "2026-03", ["dsp_lc"]),
    "franklin_templeton/Monthly": ("franklin_templeton", "2026-02", ["franklin_templeton_lc"]),
    "hdfc/Monthly": ("hdfc", "2026-08", ["hdfc_lc"]),
    "icici_prudential/ICICI": ("icici_prudential", "2026-08", ["icici_prudential_lc"]),
    "kotak_mahindra/K30": ("kotak_mahindra", "2026-08", ["kotak_mahindra_lc"]),
    "mirae_asset/miiof": ("mirae_asset", "2026-08", ["mirae_asset_lc"]),
    "motilal_oswal/IN_MF": ("motilal_oswal", "2026-03", ["motilal_oswal_lc", "ref_nifty50_motilal"]),
    "motilal_oswal/Motilal": ("motilal_oswal", "2026-04", ["motilal_oswal_lc", "ref_nifty50_motilal"]),
    "nippon_india/NIMF-MONTHLY-PORTFOLIO-31-Aug": ("nippon_india", "2026-08", ["nippon_india_lc", "ref_niftybank_nippon"]),
    "nippon_india/NIMF-MONTHLY-PORTFOLIO-31-Mar": ("nippon_india", "2026-03", ["nippon_india_lc", "ref_niftybank_nippon"]),
    "quant/quant": ("quant", "2026-02", ["quant_lc"]),
    "sbi/sbi": ("sbi", "2026-08", ["sbi_lc"]),
    "sbi_xlsx/All": ("sbi", "2025-09", ["sbi_lc"]),
    "sundaram/monthly": ("sundaram", "2025-09", ["sundaram_lc"]),
    "tata/Monthly": ("tata", "2026-04", ["tata_lc"]),
    "uti/2025-10": ("uti", "2025-10", ["uti_lc"]),
    "uti/2026-04": ("uti", "2026-04", ["uti_lc"]),
}


@pytest.fixture
def box(tmp_path, monkeypatch):
    """An empty raw store and inbox in a temporary folder, for the 2026-08 window."""
    raw = tmp_path / "data" / "raw"
    paths = dict(ROOT=tmp_path, RAW=raw, RAW_PORTFOLIOS=raw / "portfolios", RAW_TER=raw / "ter", RAW_BENCHMARK=raw / "benchmark",
                 RAW_ARCHIVE=raw / "_archive", RAW_MANIFEST=raw / "manifest.jsonl", INBOX=tmp_path / "data" / "inbox",
                 OPS=tmp_path / "data" / "ops")
    window = dict(RELEASE="2026-08", NAV_START=date(2023, 9, 1), WINDOW_START=date(2024, 9, 1),
                  HOLDINGS_START=date(2025, 9, 1), WINDOW_END=date(2026, 8, 31))
    for k, v in (paths | window).items():
        monkeypatch.setattr(config, k, v)
    for k in ("RAW_PORTFOLIOS", "RAW_TER", "RAW_BENCHMARK", "INBOX", "OPS"):
        paths[k].mkdir(parents=True)
    return tmp_path


def drop(src, name):
    """Put a real file (or given bytes) into the inbox under some name."""
    p = config.INBOX / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(src if isinstance(src, bytes) else src.read_bytes())
    return p


def go(**kw):
    """Run the inbox; return this run's results by original name."""
    seen = len(manifest())
    inbox.run(**kw)
    return {r["original_name"]: r for r in manifest()[seen:]}


def manifest():
    p = config.RAW_MANIFEST
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def filed_paths():
    return sorted(p.relative_to(config.RAW).as_posix() for p in config.RAW.rglob("*") if p.is_file() and p != config.RAW_MANIFEST)


def test_every_amc_file_is_recognised_under_a_meaningless_name(box):
    sources = {k: next(p for p in (FX / "portfolios" / k.split("/")[0]).iterdir() if p.name.startswith(k.split("/")[1]))
               for k in EXPECTED}
    assert len(sources) == sum(p.is_file() for p in (FX / "portfolios").rglob("*"))         # no fixture left out
    names = {k: f"download ({i}){src.suffix}" for i, (k, src) in enumerate(sources.items())}
    for k, src in sources.items():
        drop(src, names[k])
    got = go()
    for k, (slug, month, funds) in EXPECTED.items():
        r = got[names[k]]
        want = f"data/raw/portfolios/{slug}/{month}__{names[k]}"
        assert (r["outcome"], r["filed_path"], r["month"], r["funds"]) == ("filed", want, month, funds), k
        assert sha256(box / want) == sha256(sources[k]) == r["sha256"]
        assert (config.INBOX / "_done" / names[k]).exists() and not (config.INBOX / names[k]).exists()
    # what the inbox filed is what the rest of the pipeline finds, without reading the files again
    t = filed.table()
    assert len(t) == sum(len(funds) for *_, funds in EXPECTED.values()) and not any(t.problems)


def test_ter_export_and_tri_csv_go_to_their_folders(box):
    drop(FX / "ter" / "hdfc_lc_2026-08_new.xlsx", "x")
    drop(FX / "nifty100_tri_excerpt.csv", "y.txt")
    got = go()
    assert got["x"]["filed_path"] == "data/raw/ter/2026-08__x.xlsx" and got["x"]["funds"] == ["hdfc_lc"]
    assert got["y.txt"]["filed_path"] == "data/raw/benchmark/NIFTY 100_Historical_TR_01092023to30082024.csv"


def test_same_file_again_is_a_duplicate_and_is_cleared_away(box):
    drop(SBI, "first.csv")
    go()
    before = filed_paths()
    drop(SBI, "again.csv")
    r = go()["again.csv"]
    assert r["outcome"] == "duplicate" and "2026-08__first.csv" in r["reason"]
    assert filed_paths() == before and (config.INBOX / "_done" / "again.csv").exists()


def test_conflict_changes_nothing_until_the_printed_command_is_used(box):
    drop(SBI, "old.csv")
    go()
    revised = SBI.read_bytes() + b"\r\n"                     # same portfolio, different bytes: a revised upload
    drop(revised, "it's new.csv")
    r = go()["it's new.csv"]
    assert r["outcome"] == "conflict" and "data/raw/portfolios/sbi/2026-08__old.csv" in r["reason"]
    assert r["reason"].endswith("--release 2026-08 inbox --replace 'it''s new.csv'")       # PowerShell quoting
    assert (config.RAW_PORTFOLIOS / "sbi" / "2026-08__old.csv").read_bytes() == SBI.read_bytes()
    assert (config.INBOX / "it's new.csv").exists()

    r = go(replace="it's new.csv")["it's new.csv"]
    assert r["outcome"] == "filed" and "replaced data/raw/portfolios/sbi/2026-08__old.csv" in r["reason"]
    assert [p.name for p in (config.RAW_PORTFOLIOS / "sbi").iterdir()] == ["2026-08__it's new.csv"]
    kept = list(config.RAW_ARCHIVE.rglob("*.csv"))
    assert len(kept) == 1 and kept[0].read_bytes() == SBI.read_bytes()                     # archived, not lost


def test_a_replacement_is_undone_when_the_old_workbook_is_open(box, monkeypatch):
    """With the old and the new file both filed, the next build would find two portfolios for one month."""
    drop(SBI, "old.csv")
    go()
    drop(SBI.read_bytes() + b"\r\n", "new.csv")
    real = Path.unlink

    def locked(self, missing_ok=False):
        if self.name == "2026-08__old.csv" and config.RAW_ARCHIVE not in self.parents:
            raise PermissionError(13, "in use by another process")
        return real(self, missing_ok=missing_ok)
    monkeypatch.setattr(Path, "unlink", locked)
    assert inbox.run(replace="new.csv") == 1
    assert [p.name for p in (config.RAW_PORTFOLIOS / "sbi").iterdir()] == ["2026-08__old.csv"]
    assert (config.INBOX / "new.csv").exists() and list(config.RAW_ARCHIVE.rglob("*.csv")) == []
    monkeypatch.setattr(Path, "unlink", real)
    assert inbox.run(replace="new.csv") == 0                       # closed in Excel: the same command now works
    assert [p.name for p in (config.RAW_PORTFOLIOS / "sbi").iterdir()] == ["2026-08__new.csv"]


def test_the_file_to_replace_can_be_given_by_name_or_by_path(box):
    p = drop(SBI, "sub/x.csv")
    assert inbox.named("sub/x.csv") == inbox.named(str(p)) == [p]
    assert inbox.named("y.csv") == inbox.named("../inbox") == [] and inbox.run(replace="y.csv") == 1


def test_replacing_a_workbook_must_not_lose_another_fund_it_supplies(box, monkeypatch):
    old = config.RAW_PORTFOLIOS / "motilal_oswal" / "2026-08__all.xlsx"
    monkeypatch.setattr(filed, "table", lambda slug=None: pd.DataFrame(
        {"path": [old] * 2, "fund_id": ["motilal_oswal_lc", "ref_nifty50_motilal"], "month": "2026-08"}))
    with pytest.raises(inbox.Rejected, match="also supplies ref_nifty50_motilal"):
        inbox.refuse_partial_replace([old], ["motilal_oswal_lc"])
    inbox.refuse_partial_replace([old], ["motilal_oswal_lc", "ref_nifty50_motilal"])


def _workbook(title):
    p = config.OPS / "made.xlsx"
    wb = openpyxl.Workbook()
    wb.active.append([title])
    wb.save(p)
    return p.read_bytes()


def _zip_of(name):
    p = config.OPS / "made.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr(name, "x")
    return p.read_bytes()


@pytest.mark.parametrize("make,outcome,message", [
    (lambda: b"", "failed_validation", "empty"),
    (lambda: BANDHAN["Large Cap"].read_bytes()[:20000], "failed_validation", "did not finish"),
    (lambda: b"\xd0\xcf\x11\xe0" + b"\x00" * 600, "failed_validation", "damaged or password-protected"),
    ((FX / "nifty100_pr_excerpt.csv").read_bytes, "failed_validation", "price index"),
    (lambda: (FX / "nifty100_tri_excerpt.csv").read_bytes().replace(b"NIFTY 100", b"NIFTY 50"), "failed_validation", "IndexName"),
    (lambda: SBI.read_bytes().replace(b"August 31, 2026", b"August 15, 2026"), "failed_validation", "not a month-end"),
    (lambda: SBI.read_bytes().replace(b"GRAND TOTAL", b"SOMETHING ELSE"), "failed_validation", "sbi parser cannot read it"),
    (lambda: SBI.read_bytes().replace(b"August 31, 2026", b"July 31, 2025"), "out_of_window", "2025-09 to 2026-08"),
    (lambda: _workbook("Sundaram Fixed Income Portfolio"), "not_recognised", "no study fund .*Sundaram Fixed Income"),
    (lambda: _workbook("HSBC Large Cap Fund"), "not_recognised", "hsbc_lc: the project has no parser for HSBC"),
    (lambda: b"some,other,table\n1,2,3\n", "not_recognised", "no study fund"),
    (lambda: _zip_of("portfolio.csv"), "not_recognised", "extract it"),
    (lambda: b"%PDF-1.7 ...", "not_recognised", "PDF"),
    (lambda: b"  <html><body>Session expired</body></html>", "not_recognised", "web page"),
])
def test_bad_files_stay_put_with_a_reason(box, make, outcome, message):
    p = drop(make(), "file.xlsx")
    r = go()["file.xlsx"]
    assert r["outcome"] == outcome and re.search(message, r["reason"]), r["reason"]
    assert p.exists() and r["filed_path"] is None and filed_paths() == []


def test_a_file_that_does_not_add_up_to_its_own_total_is_refused(box):
    row = next(line for line in SBI.read_bytes().splitlines() if b"INE090A01021" in line)       # ICICI Bank in the fund
    drop(SBI.read_bytes().replace(row, b""), "file.csv")
    r = go()["file.csv"]
    assert r["outcome"] == "failed_validation" and "differ from the file's own total by Rs -" in r["reason"]


@pytest.mark.parametrize("src,name,want", [
    (BANDHAN["Large Cap"], "report.pdf", "bandhan/2026-08__report.pdf.xlsx"),
    (BANDHAN["Large Cap"], "no extension", "bandhan/2026-08__no extension.xlsx"),
    (BANDHAN["Large Cap"], "2025-01__renamed.xls", "bandhan/2026-08__renamed.xls"),     # wrong month prefix is dropped
    (SBI, "data.xlsx", "sbi/2026-08__data.xlsx.csv"),
])
def test_a_wrong_extension_or_month_in_the_name_is_corrected(box, src, name, want):
    drop(src, name)
    assert go()[name]["filed_path"] == f"data/raw/portfolios/{want}"
    c = filed.read(config.RAW_PORTFOLIOS / want, want.split("/")[0])                        # and the build can read it
    assert c["month"] == "2026-08" and not c["problems"]


def test_two_funds_with_the_same_file_name_do_not_overwrite_each_other(box):
    drop(BANDHAN["Large Cap"], "a/portfolio.xlsx")
    drop(BANDHAN["Nifty 100"], "b/portfolio.xlsx")
    go()
    assert filed_paths() == ["portfolios/bandhan/2026-08__portfolio (2).xlsx", "portfolios/bandhan/2026-08__portfolio.xlsx"]
    assert sorted(p.relative_to(config.INBOX).as_posix() for p in config.INBOX.rglob("*.xlsx")) == [
        "_done/a/portfolio.xlsx", "_done/b/portfolio.xlsx"]


def test_a_different_tri_value_for_a_filed_day_is_a_conflict(box):
    drop(FX / "nifty100_tri_excerpt.csv", "tri.csv")
    go()
    drop((FX / "nifty100_tri_excerpt.csv").read_bytes().replace(b"35650.62", b"35650.63"), "tri2.csv")
    assert go()["tri2.csv"]["outcome"] == "conflict"


def test_dry_run_changes_nothing_but_sees_a_clash_inside_the_batch(box, capsys):
    drop(SBI, "a.csv")
    drop(SBI.read_bytes() + b"\r\n", "b.csv")
    drop(SBI, "c.csv")
    before = sorted(box.rglob("*"))
    assert inbox.run(dry_run=True) == 1
    assert sorted(box.rglob("*")) == before and not config.RAW_MANIFEST.exists()
    outcomes = re.findall(r"^  (\w+)", capsys.readouterr().out, flags=re.M)
    assert outcomes == ["filed", "conflict", "duplicate"]


def test_dry_run_does_not_confuse_a_ter_export_with_a_portfolio_of_the_same_fund_and_month(box, capsys):
    drop(next((FX / "portfolios" / "hdfc").iterdir()), "a.xlsx")
    drop(FX / "ter" / "hdfc_lc_2026-08_new.xlsx", "b.xlsx")
    assert inbox.run(dry_run=True) == 0, capsys.readouterr().out


def test_a_workbook_open_in_excel_is_filed_and_left_in_place(box, monkeypatch):
    real = Path.replace

    def locked(self, target):                                # Windows refuses to move a file another program has open
        if config.INBOX in self.parents:
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real(self, target)
    monkeypatch.setattr(Path, "replace", locked)
    p = drop(SBI, "open.csv")
    r = go()["open.csv"]
    assert r["outcome"] == "filed" and "another program has it open" in r["reason"] and p.exists()
    assert sha256(box / r["filed_path"]) == sha256(SBI)


def test_a_file_another_program_has_locked_does_not_stop_the_others(box, monkeypatch, capsys):
    drop(SBI, "a.csv")
    drop(BANDHAN["Large Cap"], "b.xlsx")
    read = inbox.sha256

    def locked(p):
        if p.name == "a.csv":
            raise PermissionError(13, "in use by another process")
        return read(p)
    monkeypatch.setattr(inbox, "sha256", locked)
    assert inbox.run() == 1                                        # something still needs a decision
    out = capsys.readouterr().out
    assert "not_finished" in out and "Close the file" in out and "1 filed, 1 not_finished" in out
    assert (config.INBOX / "a.csv").exists()


def test_a_bad_copy_is_noticed_before_the_original_is_touched(box, monkeypatch):
    p = drop(SBI, "x.csv")
    monkeypatch.setattr(inbox.shutil, "copyfile", lambda a, b: Path(b).write_bytes(b"half"))
    with pytest.raises(OSError, match="does not match"):
        inbox.copy_checked(p, config.RAW_PORTFOLIOS / "sbi" / "x.csv", sha256(SBI))
    assert p.read_bytes() == SBI.read_bytes() and filed_paths() == []


def test_lock_files_and_system_files_are_not_downloads(box):
    for n in ("~$open.xlsx", ".gitignore", "desktop.ini", "Thumbs.db", "_done/old.csv"):
        drop(b"x", n)
    assert inbox.waiting() == []


def test_the_filed_index_is_rebuilt_when_the_fund_list_changes(box, monkeypatch):
    drop(SBI, "x.csv")
    go()
    monkeypatch.setattr(filed, "read", lambda *a: pytest.fail("the kept answer should have been used"))
    assert list(filed.table().fund_id) == ["sbi_lc"]
    monkeypatch.setattr(filed, "study_funds", lambda: {"another fund": "x_lc"})
    monkeypatch.setattr(filed, "read", lambda *a: {"month": None, "funds": [], "problems": ["read again"]})
    assert list(filed.table().problems) == [["read again"]]


def test_an_unreadable_filed_file_is_reported_not_hidden(box):
    p = config.RAW_PORTFOLIOS / "sbi" / "broken.xlsx"
    p.parent.mkdir()
    shutil.copyfile(FX / "nifty100_tri_excerpt.csv", p)
    assert "cannot be read" in filed.table().problems[0][0]
