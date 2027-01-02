"""The monthly refresh with the network replaced: AMFI's answers are the verbatim excerpts in tests/fixtures. Nothing here
was run against the live sites."""
from collections import Counter
from datetime import date
from pathlib import Path

import pytest

from src import config
from src.ingest.amfi import HISTORY_HEADER
from src.ops import refresh, release
from src.ops.release import ReleaseError

FX = Path(__file__).parent / "fixtures"
NAVALL = (FX / "navall_excerpt.txt").read_text(encoding="utf-8")                    # large-cap NAVs dated 24-Sep-2026
HISTORY = (FX / "history_excerpt_2024-09-02.txt").read_text(encoding="utf-8")
LIQUID_SUNDAY = (f"{HISTORY_HEADER}\nOpen Ended Schemes ( Debt Scheme - Liquid Fund )\nAn AMC Mutual Fund\n"
                 "1;A Liquid Fund;Direct Plan;Growth;INF000000001;-;1000.0;01-Sep-2024\n")
V1 = (config.RELEASES / "2026-08.toml").read_text(encoding="utf-8")


@pytest.fixture
def amfi(tmp_path, monkeypatch):
    """Empty releases and AMFI folders holding only an older release, and a fake AMFI."""
    monkeypatch.setattr(config, "RELEASES", tmp_path / "releases")
    monkeypatch.setattr(config, "RAW_AMFI", tmp_path / "amfi")
    monkeypatch.delenv(release.ENV, raising=False)
    config.RELEASES.mkdir()
    old = V1.replace("2026-08", "2026-07").replace("2026-09-24", "2026-08-13").replace("2024-09-02", "2024-08-01")
    (config.RELEASES / "2026-07.toml").write_text(old, encoding="utf-8")
    monkeypatch.setattr(refresh, "fetch_navall", lambda: NAVALL)
    monkeypatch.setattr(refresh, "fetch_history", lambda d: LIQUID_SUNDAY if d == date(2024, 9, 1) else HISTORY)
    return tmp_path


def test_starting_2026_08_from_amfis_files_gives_v1s_release(amfi):
    path = refresh.start("2026-08")
    assert release.load(path) == release.load(Path(__file__).parents[1] / "releases" / "2026-08.toml")
    # 1-Sep-2024 was a Sunday with liquid-fund NAVs only: not a survivorship snapshot, and not kept
    assert sorted(p.name for p in config.RAW_AMFI.iterdir()) == ["NAVAll_2026-09-24.txt", "NAVHistory_2024-09-02.txt"]
    assert (config.RAW_AMFI / "NAVAll_2026-09-24.txt").read_bytes() == NAVALL.encode("utf-8")


def test_a_month_that_has_not_ended_cannot_start(amfi):
    with pytest.raises(ReleaseError, match="2026-09 cannot start yet.*dated 2026-09-24 and the month ends 2026-09-30"):
        refresh.start("2026-09")
    assert not (config.RELEASES / "2026-09.toml").exists()


def test_a_renamed_large_cap_category_is_explained(amfi, monkeypatch):
    monkeypatch.setattr(refresh, "fetch_navall", lambda: NAVALL.replace("Large Cap Fund)", "Largecap Fund)"))
    with pytest.raises(ReleaseError, match="no funds under .*Large Cap Fund.*may have been renamed"):
        refresh.start("2026-08")
    assert not (config.RELEASES / "2026-08.toml").exists()


def test_a_day_without_any_nav_is_skipped_but_a_network_failure_is_not_a_holiday(amfi, monkeypatch):
    monkeypatch.setattr(refresh, "fetch_history", lambda d: f"{HISTORY_HEADER}\n" if d == date(2024, 9, 1) else HISTORY)
    assert refresh.first_large_cap_day(date(2024, 9, 1)) == date(2024, 9, 2)

    def down(d):
        raise RuntimeError("GET failed after 3 tries")
    monkeypatch.setattr(refresh, "fetch_history", down)
    with pytest.raises(RuntimeError, match="GET failed"):
        refresh.start("2026-08")
    assert not (config.RELEASES / "2026-08.toml").exists()


def test_a_pinned_amfi_file_is_never_replaced_by_a_later_download_of_the_same_day(amfi):
    pinned = refresh.keep("NAVAll_2026-09-24.txt", "as pinned")
    assert refresh.archive_navall()[0] == pinned and pinned.read_text() == "as pinned"


@pytest.fixture
def parts(monkeypatch):
    """Every part of the refresh replaced by one that notes it ran."""
    ran = []
    for owner, name in ((refresh, "fund_list"), (refresh.nav, "run"), (refresh, "ter_pages"), (refresh.inbox, "process"),
                        (refresh.benchmark, "run"), (refresh.status, "run")):
        what = f"{owner.__name__.split('.')[-1]}.{name}"
        monkeypatch.setattr(owner, name, lambda what=what: ran.append(what) or 0)
    return ran


ORDER = ["refresh.fund_list", "nav.run", "refresh.ter_pages", "inbox.process", "benchmark.run", "status.run"]


def test_builds_only_when_nothing_is_missing(parts, monkeypatch, capsys):
    assert refresh.run(build=lambda: parts.append("build") or 0) == 0
    assert parts == ORDER + ["build"] and "Publish it with" in capsys.readouterr().out
    monkeypatch.setattr(refresh.status, "run", lambda: 1)
    assert refresh.run(build=lambda: pytest.fail("must not build")) == 1
    assert "run the same command again" in capsys.readouterr().out


def test_an_unsettled_file_in_the_inbox_stops_the_build(parts, monkeypatch, capsys):
    """A re-issued workbook waits as a conflict: building without it would publish the figures it corrects."""
    monkeypatch.setattr(refresh.inbox, "process", lambda: Counter(filed=3, conflict=1))
    assert refresh.run(build=lambda: pytest.fail("must not build")) == 1
    assert "Not built: data/inbox holds a file that would change the result" in capsys.readouterr().out
    monkeypatch.setattr(refresh.inbox, "process", lambda: Counter(filed=3, out_of_window=1, not_recognised=2))
    assert refresh.run(build=lambda: 0) == 0                      # next month's file, or a stray one, changes nothing here


def test_a_failed_gate_is_passed_on(parts, capsys):
    assert refresh.run(build=lambda: 1) == 1 and "Publish" not in capsys.readouterr().out


def test_a_failed_fetch_does_not_stop_the_inbox_or_the_status(parts, monkeypatch, capsys):
    def down():
        raise refresh.nav.SourceError("mfapi.in is behind AMFI")
    monkeypatch.setattr(refresh.nav, "run", down)
    refresh.run(build=lambda: 0)
    assert parts == [p for p in ORDER if p != "nav.run"]
    assert "NAV history did not finish: mfapi.in is behind" in capsys.readouterr().out


def test_ter_fetches_only_what_is_missing_and_repeats_months_cached_too_early(monkeypatch):
    done = []
    monkeypatch.setattr(refresh, "fetch_ter_again", done.append)
    monkeypatch.setattr(refresh.ter_api, "fetch_window", lambda: done.append("window") or 0)
    monkeypatch.setattr(refresh.status, "ter_gaps", lambda sm: ([], [(9, "2026-11", 15)]))
    refresh.ter_pages()
    assert done == [(9, "2026-11", 15)]                     # nothing missing: the hour-long window fetch is not started
    monkeypatch.setattr(refresh.status, "ter_gaps", lambda sm: ([(9, "2026-11", 74)], []))
    refresh.ter_pages()
    assert done[1:] == ["window"]
    monkeypatch.setattr(refresh.ter_api, "fetch_window", lambda: 1)
    with pytest.raises(RuntimeError, match="run the same command again"):
        refresh.ter_pages()
