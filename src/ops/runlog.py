"""Run log: data/ops/run.json records the last build, so "did it all pass, and on what code?" has one answer.

Written after every step, so a crash, a failed step or a power cut leaves the truth on disk: a step that never ran is
simply not listed, and the gates (src/ops/gates.py) refuse a build with a missing or failed step.
"""
from __future__ import annotations

import json
import platform
import subprocess
import time
from collections.abc import Callable
from datetime import datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from src import config

PACKAGES = ("pandas", "numpy", "pyarrow", "duckdb", "openpyxl", "xlrd", "requests", "pytest")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path: Path, obj) -> Path:
    """Write to a temporary file, then rename: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)
    return path


def git(*args: str) -> str | None:
    """Output of a git command, or None where git or the repository is not available."""
    try:
        r = subprocess.run(["git", *args], cwd=config.ROOT, capture_output=True, text=True, encoding="utf-8", check=False)
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def versions() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for p in PACKAGES:
        try:
            out[p] = metadata.version(p)
        except metadata.PackageNotFoundError:
            out[p] = None
    return out


class RunLog:
    def __init__(self, release: str, path: Path | None = None):
        self.path = path or config.OPS / "run.json"
        started = now()
        changed = git("status", "--porcelain", "--untracked-files=no")
        self.record: dict[str, Any] = {
            "run_id": f"{release}-{started}", "release": release, "started_at": started, "finished_at": None,
            "git_sha": git("rev-parse", "HEAD"), "git_dirty": None if changed is None else bool(changed),
            "python": platform.python_version(), "packages": versions(), "steps": []}
        write_json(self.path, self.record)

    def run(self, step: str, fn: Callable[[], int]) -> int:
        """Run one step and record it. An exception counts as a failure and is passed on."""
        t0, status = time.perf_counter(), "fail"
        try:
            rc = fn()
            status = "fail" if rc else "pass"
            return rc
        finally:
            self.record["steps"].append({"step": step, "status": status, "seconds": round(time.perf_counter() - t0, 2)})
            write_json(self.path, self.record)

    def finish(self) -> None:
        self.record["finished_at"] = now()
        write_json(self.path, self.record)
