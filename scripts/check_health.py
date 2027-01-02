"""Is the published data current, and do its sources still answer in the form the parsers were written for?

    python scripts/check_health.py [--report health.md] [--open-issue body.md]

.github/workflows/monitor.yml runs this on a schedule and keeps one GitHub issue in step with the result. It needs only the
Python standard library, so it runs on a bare machine. Four checks:

  release      months between site/data/v1/meta.json and the newest month whose portfolios must be public. SEBI gives fund
               houses 10 days after month end; month M counts as due from the 12th of M+1.
  amfi_navall  the first line of AMFI's NAVAll.txt is the header src/ingest/amfi.py expects
  mfapi        one scheme's history has the keys src/ingest/nav.py reads
  amfi_ter     one page of AMFI's expense-ratio API has the paging block and row fields src/ingest/ter_api*.py read

ok, warning or error. A source that cannot be reached is a warning, because the network, an outage or a block on the
machine's address says nothing about the format; so is a web page in place of the data, which is what a block looks like.
Data in another form is an error: the next refresh would stop on it. AMFI has been seen to answer a busy moment with a
broken body, so a wrong reply counts only when it comes back three times in a row.

Exit code 0 means the checks ran; what they found is in the output.
"""
from __future__ import annotations

import argparse
import ast
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
META = ROOT / "site" / "data" / "v1" / "meta.json"
DUE_DAY = 12                 # SEBI's deadline is the 10th; two days for uploads that land late in the evening
TIMEOUT_S = 20
TRIES, PAUSE_S = 3, 10
MFAPI_SCHEME = 118825        # Mirae Asset Large Cap, direct growth: the scheme in the parser's own test file
TER_AMC = 9                  # HDFC, the AMC the reader of this API was first tested on
HEADERS = {"User-Agent": "data-health-check/1.0"}
LABELS = {"release": "Published release", "amfi_navall": "AMFI NAV file", "mfapi": "mfapi.in NAV history",
          "amfi_ter": "AMFI expense ratios"}
MARKER = re.compile(r"<!-- data-health: ([a-z_, ]*) -->")

Fetch = Callable[[str, int | None], str]


class Unreachable(Exception):
    """No usable reply. Says nothing about the format."""


class Changed(Exception):
    """A reply the parsers would refuse."""


@dataclass(frozen=True)
class Result:
    check: str
    status: str              # ok | warning | error
    detail: str


# ---- dates -------------------------------------------------------------------------------------
def month_index(month: str) -> int:
    m = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])", month)
    if not m:
        raise ValueError(f"expected a month like 2026-08, got {month!r}")
    return int(m[1]) * 12 + int(m[2]) - 1


def month_name(index: int) -> str:
    return f"{index // 12}-{index % 12 + 1:02d}"


def newest_due(today: date) -> str:
    """The latest month whose portfolios must be public: last month from the 12th, the month before until then."""
    this_month = today.year * 12 + today.month - 1
    return month_name(this_month - (1 if today.day >= DUE_DAY else 2))


def check_release(meta: Path, today: date) -> Result:
    due = newest_due(today)
    try:
        release = json.loads(meta.read_text(encoding="utf-8"))["release"]
        behind = month_index(due) - month_index(release)
    except (OSError, ValueError, KeyError, TypeError) as e:
        return Result("release", "error", f"The published release cannot be read from {meta.name} ({type(e).__name__}: {e}).")
    if behind <= 0:
        return Result("release", "ok", f"Release {release} is the newest month that is due.")
    return Result("release", "error",
                  f"{behind} month{'s' if behind > 1 else ''} behind: the site shows {release} and portfolios for {due} are due "
                  f"to be public. Start with `python run_pipeline.py --release {due} refresh`.")


# ---- sources -----------------------------------------------------------------------------------
def constant(module: str, name: str):
    """A plain value assigned at the top of a module, read without importing it: the parsers need pandas, this must not.
    Reading it there means a parser and its probe cannot expect different things."""
    for node in ast.parse((ROOT / module).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise LookupError(f"{module} no longer assigns {name} a plain value; scripts/check_health.py reads it from there")


def quoted(x) -> str:
    """Text that came from a source, shortened, as a code span: GitHub must not read names or markup out of it."""
    return "`" + re.sub(r"[`|\s]+", " ", str(x))[:200] + "`"


def fetch(url: str, limit: int | None = None) -> str:
    """The reply's text, or only its first `limit` bytes."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=TIMEOUT_S) as r:
            return r.read(limit).decode("utf-8-sig", errors="replace")
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise Changed(f"the address no longer exists (HTTP {e.code})") from e
        raise Unreachable(f"HTTP {e.code}") from e
    except (OSError, http.client.HTTPException) as e:        # no address, no connection, timeout, cut off
        raise Unreachable(f"no connection ({quoted(getattr(e, 'reason', e))})") from e


def _data(text: str) -> str:
    if not text.strip():
        raise Unreachable("an empty reply")
    if text.lstrip()[:1] == "<":
        raise Unreachable("a web page came back instead of the data, usually a block or an outage notice")
    return text


def _json_object(text: str) -> dict:
    try:
        obj = json.loads(_data(text))
    except ValueError as e:
        raise Changed(f"the reply is not JSON ({e})") from e
    if not isinstance(obj, dict):
        raise Changed(f"expected a JSON object, got {type(obj).__name__}")
    return obj


def probe_navall(get: Fetch) -> str:
    want = constant("src/ingest/amfi.py", "NAVALL_HEADER")
    first = _data(get(constant("src/config.py", "AMFI_NAVALL_URL"), 1000)).splitlines()[0].strip()
    if first != want:
        raise Changed(f"the first line is {quoted(first)}, expected {quoted(want)}")
    return "The header line is unchanged."


def probe_mfapi(get: Fetch) -> str:
    obj = _json_object(get(constant("src/config.py", "MFAPI_URL").format(code=MFAPI_SCHEME), None))
    meta, rows = obj.get("meta"), obj.get("data")
    if obj.get("status") != "SUCCESS" or not isinstance(meta, dict) or not isinstance(rows, list) or not rows:
        raise Changed(f"expected status SUCCESS, meta and data; got {quoted({'status': obj.get('status'), 'keys': sorted(obj)})}")
    if missing := {"scheme_code", "scheme_category", "isin_growth"} - set(meta):
        raise Changed(f"meta lacks {sorted(missing)}")
    if meta["scheme_code"] != MFAPI_SCHEME:
        raise Changed(f"asked for scheme {MFAPI_SCHEME}, got {quoted(meta['scheme_code'])}")
    row = rows[0]
    if not isinstance(row, dict) or set(row) != {"date", "nav"} or not re.fullmatch(r"\d{2}-\d{2}-\d{4}", str(row["date"])):
        raise Changed(f"a NAV row is {quoted(row)}, expected a date like 24-09-2026 and a nav")
    return f"Scheme {MFAPI_SCHEME} has the expected keys; its newest NAV is dated {row['date']}."


def probe_ter(get: Fetch, month: str) -> str:
    query = {"MF_ID": TER_AMC, "Month": f"{month[5:]}-{month[:4]}", "strCat": -1, "strType": 1, "pageSize": 100, "page": 1}
    obj = _json_object(get(f"{constant('src/config.py', 'AMFI_TER_API_URL')}?{urllib.parse.urlencode(query)}", None))
    meta, paging = obj.get("meta"), constant("src/ingest/ter_api.py", "PAGINATION")
    if not isinstance(meta, dict) or not set(paging) <= set(meta):
        raise Changed(f"expected a meta block with {list(paging)}, got {quoted(sorted(meta if isinstance(meta, dict) else obj))}")
    lists = [v for v in obj.values() if isinstance(v, list)]
    if len(lists) != 1 or not lists[0] or not isinstance(lists[0][0], dict):
        raise Changed(f"expected one list of rows for {month}, got {quoted({'keys': sorted(obj), 'meta': meta})}")
    got, parser = set(lists[0][0]), "src/ingest/ter_api_parse.py"
    ids, plans = constant(parser, "ID_KEYS"), constant(parser, "PLAN_PREFIX").values()
    known = [ids | {p + f for p in plans for f in spec.values()} for spec in constant(parser, "FIELDS").values()]
    if got not in known:
        near = min(known, key=lambda k: len(k ^ got))
        raise Changed(f"row fields changed: new {quoted(sorted(got - near))}, gone {quoted(sorted(near - got))}")
    return f"The page for {month} has the expected paging block and row fields."


def probe(check: str, ask: Callable[[], str], pause: Callable[[float], None] = time.sleep) -> Result:
    """Run one probe. An unreachable source is reported at once; a wrong reply only when it is wrong every time."""
    why = ""
    for attempt in range(TRIES):
        if attempt:
            pause(PAUSE_S)
        try:
            return Result(check, "ok", ask())
        except Unreachable as e:
            return Result(check, "warning", f"Could not be checked: {e}.")
        except Changed as e:
            why = str(e)
    return Result(check, "error", f"Changed: {why}. The next refresh will stop here until the reader is updated.")


def run_checks(today: date, meta: Path = META, get: Fetch = fetch, pause: Callable[[float], None] = time.sleep) -> list[Result]:
    due = newest_due(today)
    return [check_release(meta, today),
            probe("amfi_navall", lambda: probe_navall(get), pause),
            probe("mfapi", lambda: probe_mfapi(get), pause),
            probe("amfi_ter", lambda: probe_ter(get, due), pause)]


# ---- the issue ---------------------------------------------------------------------------------
def unresolved(results: list[Result], open_issue: str | None) -> list[str]:
    """Checks the issue has to list: those that fail now, and those that failed before and could not be checked this time."""
    m = MARKER.search(open_issue or "")
    before = set(re.split(r"[, ]+", m[1])) if m else set()
    return [r.check for r in results if r.status == "error" or (r.status == "warning" and r.check in before)]


def decide(results: list[Result], open_issue: str | None) -> str:
    """open | update | close | none. A warning alone opens nothing, and does not close an issue about the same check."""
    if unresolved(results, open_issue):
        return "open" if open_issue is None else "update"
    return "none" if open_issue is None else "close"


def report(results: list[Result], open_issue: str | None, checked: str) -> tuple[str, str]:
    """(issue title, issue body). The first line of the body records what is unresolved, for the next run."""
    todo = unresolved(results, open_issue)
    rows = [f"| {LABELS[r.check]} | {r.status} | {r.detail} |" for r in results]
    title = f"Data health: {', '.join(LABELS[c] for c in todo)}" if todo else "Data health: nothing to do"
    return title, "\n".join([f"<!-- data-health: {', '.join(todo)} -->", "| Check | Result | Detail |", "|---|---|---|", *rows,
                             "", checked]) + "\n"


def main(argv: list[str] | None = None, *, today: date | None = None, meta: Path = META, get: Fetch = fetch,
         pause: Callable[[float], None] = time.sleep) -> int:
    ap = argparse.ArgumentParser(description="Check that the published data is current and its sources are unchanged.")
    ap.add_argument("--report", type=Path, help="write the issue text here")
    ap.add_argument("--open-issue", type=Path, help="text of the issue that is open now; a missing file means none is")
    a = ap.parse_args(argv)
    now = datetime.now(UTC)
    open_issue = a.open_issue.read_text(encoding="utf-8") if a.open_issue and a.open_issue.exists() else None
    results = run_checks(today or now.date(), meta, get, pause)
    run = os.environ.get("RUN_URL")
    title, body = report(results, open_issue, f"Checked {now:%Y-%m-%d %H:%M} UTC{f' by {run}' if run else ''}.")
    action = decide(results, open_issue)
    print(f"{title} -> {action}\n\n{body}")
    if a.report:
        a.report.write_text(body, encoding="utf-8")
    if out := os.environ.get("GITHUB_OUTPUT"):
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"action={action}\ntitle={title}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
