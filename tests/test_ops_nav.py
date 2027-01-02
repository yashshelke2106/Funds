"""The NAV cache: which schemes are fetched again, and what a later fetch must not change. The network is replaced by
answers cut from a real mfapi file (scheme 118825); no row is altered except where a test says so."""
import copy
import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from src import config
from src.ingest import nav
from src.ingest.nav import SourceError, parse_mfapi

FX = Path(__file__).parent / "fixtures"
REAL = json.loads((FX / "mfapi_118825_excerpt.json").read_text(encoding="utf-8"))      # newest first
CODE = 118825
DATES = [pd.to_datetime(d["date"], format="%d-%m-%Y").date() for d in REAL["data"]]
MAP = pd.DataFrame({"fund_id": ["mirae_asset_lc"], "scheme_name": ["Mirae Asset Large Cap Fund"],
                    "direct_code": [CODE], "regular_code": [CODE]})


def answer(skip=0):
    """The real answer as it stood `skip` trading days earlier."""
    return {**copy.deepcopy(REAL), "data": copy.deepcopy(REAL["data"][skip:])}


class Net:
    """Stands in for mfapi.in: returns `payload` and remembers every address asked for."""
    def __init__(self):
        self.payload, self.calls = answer(), []

    def get(self, url, timeout):
        self.calls.append(url)
        return type("Response", (), {"raise_for_status": lambda _: None, "json": lambda _: self.payload})()


@pytest.fixture
def net(monkeypatch):
    net = Net()
    monkeypatch.setattr(nav.requests, "get", net.get)
    monkeypatch.setattr(config, "HTTP_SLEEP_S", 0)
    return net


@pytest.fixture
def cache(tmp_path, monkeypatch):
    for name in ("RAW_NAV", "REFERENCE", "INTERIM", "QUALITY"):
        monkeypatch.setattr(config, name, tmp_path)
    monkeypatch.setattr(config, "RAW_ARCHIVE", tmp_path / "_archive")
    return tmp_path


def save(folder, payload):
    (folder / f"{CODE}.json").write_text(json.dumps(payload), encoding="utf-8")


def test_only_a_scheme_that_ends_too_early_is_fetched(cache, net):
    save(cache, answer())
    nav.bring_up_to_date({CODE: DATES[0]}, MAP, offline=False)
    assert net.calls == []                                # the cache reaches the cut-off exactly
    save(cache, answer(skip=2))
    nav.bring_up_to_date({CODE: DATES[2]}, MAP, offline=False)
    assert net.calls == []                                # an older release does not need the newer days
    nav.bring_up_to_date({CODE: DATES[0]}, MAP, offline=False)
    assert len(net.calls) == 1 and nav.behind({CODE: DATES[0]}) == {}


def test_offline_stops_and_names_the_scheme(cache, net):
    save(cache, answer(skip=2))
    message = rf"{CODE} Mirae Asset Large Cap Fund.*ends {DATES[2]}, needs {DATES[0]}.*without --offline"
    with pytest.raises(SourceError, match=message):
        nav.bring_up_to_date({CODE: DATES[0]}, MAP, offline=True)
    (cache / f"{CODE}.json").unlink()
    with pytest.raises(SourceError, match="no file"):
        nav.bring_up_to_date({CODE: DATES[0]}, MAP, offline=True)
    assert net.calls == []


def test_mfapi_not_caught_up_yet_says_try_again_tomorrow(cache, net):
    save(cache, answer(skip=2))
    net.payload = answer(skip=1)
    with pytest.raises(SourceError, match="behind AMFI for 1 scheme.*tomorrow"):
        nav.bring_up_to_date({CODE: DATES[0]}, MAP, offline=False)


def test_a_bad_answer_never_replaces_the_cached_file(cache, net):
    save(cache, answer(skip=2))
    before = (cache / f"{CODE}.json").read_bytes()
    net.payload = {"status": "ERROR", "data": []}
    with pytest.raises(SourceError, match="status"):
        nav.bring_up_to_date({CODE: DATES[0]}, MAP, offline=False)
    assert (cache / f"{CODE}.json").read_bytes() == before


def test_a_changed_past_nav_is_announced_and_the_old_file_kept(cache, net, capsys):
    save(cache, answer(skip=2))
    before = (cache / f"{CODE}.json").read_bytes()
    net.payload = answer()
    net.payload["data"][5]["nav"] = "1.00000"         # mfapi rewrites history
    nav.bring_up_to_date({CODE: DATES[0]}, MAP, offline=False)
    assert "changed or dropped 1 past NAV(s)" in capsys.readouterr().out
    assert (cache / "_archive" / "nav" / f"{CODE}_to_{DATES[2]}.json").read_bytes() == before


def test_cut_off_is_the_schemes_own_date_not_the_files(monkeypatch):
    # NAVAll_2026-09-27.txt is dated a Sunday because liquid funds have a NAV then; equity NAVs in it end on Friday
    monkeypatch.setattr(nav, "navall_snapshot", lambda: FX / "navall_excerpt.txt")          # equity rows dated 24-Sep-2026
    monkeypatch.setattr(config, "NAVALL_SNAPSHOT_DATE", date(2026, 9, 27))
    assert nav.cutoffs([119528, 999]) == {119528: date(2026, 9, 24), 999: date(2026, 9, 27)}


def test_an_old_release_is_unchanged_after_a_later_fetch(cache, monkeypatch):
    """The parquet of a release whose cut-off is two days back is the same bytes before and after newer NAVs arrive."""
    MAP.assign(role="active", direct_isin="x", regular_isin="x").to_csv(cache / "scheme_map.csv", index=False)
    monkeypatch.setattr(nav, "cutoffs", lambda codes: {CODE: DATES[2]})
    save(cache, answer(skip=2))
    before = nav.run(offline=True).read_bytes(), (cache / "universe.csv").read_bytes()
    save(cache, answer())                                   # refetched later for the next release
    assert (nav.run(offline=True).read_bytes(), (cache / "universe.csv").read_bytes()) == before
    assert parse_mfapi(answer(), CODE)[1].nav_date.max() > DATES[2]
