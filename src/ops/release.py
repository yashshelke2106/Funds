"""Release definitions: one small TOML file per study month, releases/<YYYY-MM>.toml.

The file names the month the study ends in, the length of each window and the two AMFI snapshots. src/config.py turns
it into the date constants the pipeline reads, so a new month is a new file and not a code edit. The release is the one
named by the environment variable CLOSET_RELEASE (run_pipeline.py --release sets it), else the newest file.

A file that is missing, incomplete or inconsistent stops everything: a wrong date here would shift every figure without
any other check noticing. This module must not import src.config, because config imports it.
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

ENV = "CLOSET_RELEASE"
NAME_RE = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
FIELDS = {"as_of": str, "window_months": int, "holdings_months": int, "lookback_months": int,
          "navall_snapshot": date, "survivorship_snapshot": date}
# The metrics, their column names (excess_24m, rs_per_lakh_2y) and the memo are written for 24 months.
WINDOW_MONTHS = 24
MIN_LOOKBACK_MONTHS = 12        # rolling 12-month figures must exist for every month of the window (D-004)
SNAPSHOT_SLACK_DAYS = 10        # the survivorship snapshot is the first NAV day of the window (D-007)


class ReleaseError(RuntimeError):
    """The release file is missing or wrong. The message says what to change."""


def add_months(first_of_month: date, n: int) -> date:
    y, m = divmod(first_of_month.year * 12 + first_of_month.month - 1 + n, 12)
    return date(y, m + 1, 1)


@dataclass(frozen=True)
class Release:
    as_of: str
    window_months: int
    holdings_months: int
    lookback_months: int
    navall_snapshot: date
    survivorship_snapshot: date

    @property
    def last_month(self) -> date:
        return date.fromisoformat(f"{self.as_of}-01")

    @property
    def window_end(self) -> date:
        return add_months(self.last_month, 1) - timedelta(days=1)

    @property
    def window_start(self) -> date:
        return add_months(self.last_month, 1 - self.window_months)

    @property
    def holdings_start(self) -> date:
        return add_months(self.last_month, 1 - self.holdings_months)

    @property
    def nav_start(self) -> date:
        return add_months(self.window_start, -self.lookback_months)


def check_name(name: str) -> str:
    if not NAME_RE.fullmatch(name):
        raise ReleaseError(f"release {name!r} is not a month: write it as YYYY-MM, for example 2026-08")
    return name


def problems(r: Release) -> list[str]:
    """Everything wrong with the values, so one run shows all of it."""
    out = []
    if r.window_months != WINDOW_MONTHS:
        out.append(f"window_months = {r.window_months}, but the metrics and the memo are written for {WINDOW_MONTHS}")
    if not 1 <= r.holdings_months <= r.window_months:
        out.append(f"holdings_months = {r.holdings_months} must be between 1 and window_months")
    if r.lookback_months < MIN_LOOKBACK_MONTHS:
        out.append(f"lookback_months = {r.lookback_months} must be at least {MIN_LOOKBACK_MONTHS}")
    if out:
        return out                      # the dates below depend on these numbers
    if r.navall_snapshot < r.window_end:
        out.append(f"navall_snapshot = {r.navall_snapshot} is before the window ends ({r.window_end})")
    if not r.window_start <= r.survivorship_snapshot <= r.window_start + timedelta(days=SNAPSHOT_SLACK_DAYS):
        out.append(f"survivorship_snapshot = {r.survivorship_snapshot} must be the first NAV day of the window, "
                   f"which starts {r.window_start}")
    return out


def load(path: Path) -> Release:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))      # Notepad may add a byte-order mark
    except tomllib.TOMLDecodeError as e:
        raise ReleaseError(f"{path}: not valid TOML ({e})") from e
    missing, unknown = sorted(set(FIELDS) - set(raw)), sorted(set(raw) - set(FIELDS))
    if missing or unknown:
        raise ReleaseError(f"{path}: missing {missing or 'nothing'}, not recognised {unknown or 'nothing'}")
    for key, want in FIELDS.items():
        v = raw[key]
        if not isinstance(v, want) or isinstance(v, (bool, datetime)):
            hint = {date: "a date without quotes or time, like 2026-09-24", int: "a whole number", str: "text in quotes"}[want]
            raise ReleaseError(f"{path}: {key} = {v!r} must be {hint}")
    r = Release(**raw)
    check_name(r.as_of)
    if r.as_of != path.stem:
        raise ReleaseError(f"{path}: as_of = {r.as_of!r} does not match the file name")
    bad = problems(r)
    if bad:
        raise ReleaseError(f"{path}: " + "; ".join(bad))
    return r


def names(folder: Path) -> list[str]:
    return sorted(check_name(p.stem) for p in folder.glob("*.toml"))


def current(folder: Path, name: str | None = None) -> Release:
    """The release asked for (argument, then CLOSET_RELEASE), else the newest one on disk."""
    have = names(folder)
    name = name or os.environ.get(ENV) or (have[-1] if have else None)
    if name is None:
        raise ReleaseError(f"no release files in {folder}; the repository ships 2026-08.toml")
    if check_name(name) not in have:
        raise ReleaseError(f"release {name} has no file in {folder} (have: {', '.join(have) or 'none'}). "
                           f"To start it: python run_pipeline.py --release {name} refresh")
    return load(folder / f"{name}.toml")


def save(r: Release, folder: Path) -> Path:
    """Write a new release file. An existing one is never overwritten: its dates define published results."""
    bad = problems(r)
    if bad:
        raise ReleaseError(f"release {r.as_of} not created: " + "; ".join(bad))
    path = folder / f"{check_name(r.as_of)}.toml"
    text = "".join(f"{k} = " + (f'"{getattr(r, k)}"' if t is str else str(getattr(r, k))) + "\n" for k, t in FIELDS.items())
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(f"# Study release {r.as_of}, created by `run_pipeline.py refresh`. src/config.py derives every date from it.\n" + text)
    return path
