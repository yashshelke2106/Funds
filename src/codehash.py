"""One hash of the code that decides the published figures. The site's manifest carries it, so data made by older code is
noticed (src/publish/verify.py) and a build whose code was edited afterwards is not published (gate G1).

Standard library only: the check also runs where nothing of the pipeline is installed. Line endings do not count, because
Windows and Linux checkouts may differ in them. A changed comment does count: publishing again is cheap, missing a change is not.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CODE = ("src/config.py", "src/ingest", "src/quality", "src/warehouse", "src/metrics", "src/analysis", "src/coverage",
        "src/publish", "src/report/numbers.py", "sql")


def code_files(root: Path = ROOT) -> list[Path]:
    out: list[Path] = []
    for name in CODE:
        p = root / name
        out += [p] if p.is_file() else [f for f in p.rglob("*") if f.suffix in (".py", ".sql")]
    return sorted(out, key=lambda f: f.relative_to(root).as_posix())


def code_sha256(root: Path = ROOT) -> str:
    h = hashlib.sha256()
    for f in code_files(root):
        text = f.read_bytes().replace(b"\r\n", b"\n")
        h.update(f"{hashlib.sha256(text).hexdigest()}  {f.relative_to(root).as_posix()}\n".encode())
    return h.hexdigest()
