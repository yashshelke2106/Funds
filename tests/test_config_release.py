"""Release files and the dates src/config.py derives from them. Expected dates are written out by hand."""
import runpy
from datetime import date

import pytest

from src import config
from src.ops import release
from src.ops.release import ReleaseError

GOOD = {"as_of": '"2026-11"', "window_months": "24", "holdings_months": "12", "lookback_months": "12",
        "navall_snapshot": "2026-12-14", "survivorship_snapshot": "2024-12-02"}


def _write(folder, name="2026-11", **change):
    fields = {**GOOD, **change}
    p = folder / f"{name}.toml"
    p.write_text("".join(f"{k} = {v}\n" for k, v in fields.items() if v is not None), encoding="utf-8")
    return p


def _constants(monkeypatch, folder, name):
    """src/config.py executed afresh against another releases folder."""
    real = release.current
    monkeypatch.setattr(release, "current", lambda _folder, _name=None: real(folder, name))
    ns = runpy.run_path(str(config.ROOT / "src" / "config.py"))
    return tuple(ns[k] for k in ("NAV_START", "WINDOW_START", "HOLDINGS_START", "WINDOW_END",
                                 "SURVIVORSHIP_SNAPSHOT_DATE", "NAVALL_SNAPSHOT_DATE", "RELEASE"))


def test_2026_08_gives_exactly_the_v1_constants(monkeypatch):
    # the literal dates that were hard-coded in src/config.py until V1
    assert _constants(monkeypatch, config.RELEASES, "2026-08") == (
        date(2023, 9, 1), date(2024, 9, 1), date(2025, 9, 1), date(2026, 8, 31),
        date(2024, 9, 2), date(2026, 9, 24), "2026-08")


def test_another_month_worked_by_hand(monkeypatch, tmp_path):
    # Nov-2026: 24 months back is Dec-2024, 12 months of holdings start Dec-2025, NAVs a year earlier still
    _write(tmp_path)
    assert _constants(monkeypatch, tmp_path, "2026-11") == (
        date(2023, 12, 1), date(2024, 12, 1), date(2025, 12, 1), date(2026, 11, 30),
        date(2024, 12, 2), date(2026, 12, 14), "2026-11")


def test_february_of_a_leap_year(tmp_path):
    _write(tmp_path, "2028-02", as_of='"2028-02"', navall_snapshot="2028-03-13", survivorship_snapshot="2026-03-02")
    r = release.current(tmp_path, "2028-02")
    assert (r.window_end, r.window_start, r.holdings_start, r.nav_start) == (
        date(2028, 2, 29), date(2026, 3, 1), date(2027, 3, 1), date(2025, 3, 1))


def test_default_is_the_newest_file_and_the_environment_overrides_it(tmp_path, monkeypatch):
    monkeypatch.delenv(release.ENV, raising=False)
    _write(tmp_path)
    _write(tmp_path, "2026-08", as_of='"2026-08"', navall_snapshot="2026-09-24", survivorship_snapshot="2024-09-02")
    assert release.current(tmp_path).as_of == "2026-11"
    monkeypatch.setenv(release.ENV, "2026-08")
    assert release.current(tmp_path).as_of == "2026-08"


@pytest.mark.parametrize("change,message", [
    (dict(window_months=None), "missing .*window_months"),
    (dict(windw_months="24"), "not recognised .*windw_months"),
    (dict(as_of='"2026-10"'), "does not match the file name"),
    (dict(as_of='"2026-13"'), "is not a month"),
    (dict(window_months='"24"'), "must be a whole number"),
    (dict(holdings_months="true"), "must be a whole number"),
    (dict(window_months="36"), "written for 24"),
    (dict(holdings_months="25"), "between 1 and window_months"),
    (dict(lookback_months="6"), "at least 12"),
    (dict(navall_snapshot='"2026-12-14"'), "without quotes"),
    (dict(navall_snapshot="2026-12-14T00:00:00"), "without quotes or time"),
    (dict(navall_snapshot="2026-11-27"), "before the window ends"),
    (dict(survivorship_snapshot="2024-11-29"), "first NAV day of the window"),
    (dict(survivorship_snapshot="2024-12-20"), "first NAV day of the window"),
    (dict(as_of="2026-11 oops"), "not valid TOML"),
])
def test_bad_files_are_refused_with_the_reason(tmp_path, change, message):
    _write(tmp_path, **change)
    with pytest.raises(ReleaseError, match=message):
        release.current(tmp_path, "2026-11")


def test_unknown_release_says_how_to_start_it(tmp_path):
    _write(tmp_path)
    with pytest.raises(ReleaseError, match=r"2026-12 has no file.*have: 2026-11.*--release 2026-12 refresh"):
        release.current(tmp_path, "2026-12")
    with pytest.raises(ReleaseError, match="YYYY-MM"):
        release.current(tmp_path, "december")


def test_a_badly_named_file_is_not_skipped_silently(tmp_path):
    _write(tmp_path)
    _write(tmp_path, "2026-8")
    with pytest.raises(ReleaseError, match="'2026-8' is not a month"):
        release.current(tmp_path)


def test_saved_release_loads_back_and_is_never_overwritten(tmp_path):
    r = release.load(_write(tmp_path))
    out = tmp_path / "new"
    out.mkdir()
    assert release.load(release.save(r, out)) == r
    with pytest.raises(FileExistsError):
        release.save(r, out)


def test_a_byte_order_mark_from_notepad_is_accepted(tmp_path):
    p = _write(tmp_path)
    p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
    assert release.load(p).as_of == "2026-11"
