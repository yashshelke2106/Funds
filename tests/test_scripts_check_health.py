"""scripts/check_health.py. The good replies are verbatim excerpts of real ones (tests/fixtures, D-008); the bad ones are the
same text with one thing changed. Nothing here touches the network except one test that talks to a server on this machine."""
import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from scripts import check_health as ch
from src import config
from src.ingest import amfi, ter_api, ter_api_parse

FX = Path(__file__).parent / "fixtures"
NAVALL = (FX / "navall_excerpt.txt").read_text(encoding="utf-8")
MFAPI = (FX / "mfapi_118825_excerpt.json").read_text(encoding="utf-8")
TER_NEW = (FX / "ter_api/mf_9/2026-08/cat_15/p001.json").read_text(encoding="utf-8")
TER_OLD = (FX / "ter_api/mf_9/2024-09/cat_15/p001.json").read_text(encoding="utf-8")


class Source:
    """Answers each address with the given replies in turn (an exception is raised); the last one repeats."""

    def __init__(self, navall=NAVALL, mfapi=MFAPI, ter=TER_NEW):
        self.replies = {"NAVAll": navall, "mfapi": mfapi, "populate-te": ter}
        self.asked: list[str] = []

    def __call__(self, url, limit=None):
        self.asked.append(url)
        reply = next(v for k, v in self.replies.items() if k in url)
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        if isinstance(reply, Exception):
            raise reply
        return reply[:limit]


def run(source, tmp_path, release="2026-08", today=date(2026, 10, 1)):
    meta = tmp_path / "meta.json"
    meta.write_text(json.dumps({"release": release}), encoding="utf-8")
    pauses: list[float] = []
    return {r.check: r for r in ch.run_checks(today, meta, source, pauses.append)}, pauses


# ---- which month is due ------------------------------------------------------------------------
@pytest.mark.parametrize(("today", "due"), [
    (date(2026, 10, 11), "2026-08"), (date(2026, 10, 12), "2026-09"), (date(2026, 10, 31), "2026-09"),
    (date(2027, 1, 1), "2026-11"), (date(2027, 1, 12), "2026-12"), (date(2027, 2, 11), "2026-12"),
])
def test_a_month_is_due_from_the_12th_of_the_next(today, due):
    assert ch.newest_due(today) == due


@pytest.mark.parametrize(("release", "today", "status", "text"), [
    ("2026-08", date(2026, 10, 11), "ok", "2026-08 is the newest month"),
    ("2026-08", date(2026, 10, 12), "error", "1 month behind"),
    ("2026-08", date(2026, 12, 29), "error", "3 months behind"),
    ("2026-09", date(2026, 10, 11), "ok", "2026-09"),                     # published early
    ("Aug-2026", date(2026, 10, 1), "error", "expected a month like 2026-08"),
    (None, date(2026, 10, 1), "error", "cannot be read"),
])
def test_months_behind(tmp_path, release, today, status, text):
    r = run(Source(), tmp_path, release, today)[0]["release"]
    assert r.status == status and text in r.detail


def test_no_published_data_is_an_error(tmp_path):
    r = ch.check_release(tmp_path / "meta.json", date(2026, 10, 1))
    assert r.status == "error" and "FileNotFoundError" in r.detail


# ---- the sources -------------------------------------------------------------------------------
def test_expectations_are_the_parsers_own():
    assert ch.constant("src/ingest/amfi.py", "NAVALL_HEADER") == amfi.NAVALL_HEADER
    assert ch.constant("src/ingest/ter_api.py", "PAGINATION") == ter_api.PAGINATION
    assert ch.constant("src/ingest/ter_api_parse.py", "ID_KEYS") == ter_api_parse.ID_KEYS
    assert ch.constant("src/ingest/ter_api_parse.py", "FIELDS") == ter_api_parse.FIELDS
    for name in ("AMFI_NAVALL_URL", "MFAPI_URL", "AMFI_TER_API_URL"):
        assert ch.constant("src/config.py", name) == getattr(config, name)
    with pytest.raises(LookupError, match="NOT_THERE"):
        ch.constant("src/config.py", "NOT_THERE")


def test_real_replies_pass(tmp_path):
    src = Source()
    got, pauses = run(src, tmp_path)
    assert {r.status for r in got.values()} == {"ok"} and pauses == []
    assert "24-09-2026" in got["mfapi"].detail
    assert src.asked == [config.AMFI_NAVALL_URL, config.MFAPI_URL.format(code=118825),
                         config.AMFI_TER_API_URL + "?MF_ID=9&Month=08-2026&strCat=-1&strType=1&pageSize=100&page=1"]
    assert run(Source(ter=TER_OLD), tmp_path)[0]["amfi_ter"].status == "ok"      # both row layouts the parser knows


def _ter(change):
    d = json.loads(TER_NEW)
    change(d)
    return json.dumps(d)


def _mfapi(change):
    d = json.loads(MFAPI)
    change(d)
    return json.dumps(d)


CHANGED = {
    "navall header": ("navall", NAVALL.replace("Scheme Code;", "Code;", 1), "the first line is `Code;ISIN"),
    "mfapi status": ("mfapi", _mfapi(lambda d: d.update(status="FAIL")), "FAIL"),
    "mfapi meta key gone": ("mfapi", _mfapi(lambda d: d["meta"].pop("isin_growth")), "meta lacks ['isin_growth']"),
    "mfapi other scheme": ("mfapi", _mfapi(lambda d: d["meta"].update(scheme_code=1)), "asked for scheme 118825, got `1`"),
    "mfapi date form": ("mfapi", _mfapi(lambda d: d.update(data=[{"date": "2026-09-24", "nav": "123.1"}])), "a NAV row is"),
    "mfapi no rows": ("mfapi", _mfapi(lambda d: d.update(data=[])), "expected status SUCCESS"),
    "mfapi a list": ("mfapi", "[1]", "expected a JSON object, got list"),
    "ter paging field gone": ("ter", _ter(lambda d: d["meta"].pop("pageCount")), "expected a meta block"),
    "ter no meta": ("ter", _ter(lambda d: d.pop("meta")), "expected a meta block"),
    "ter no rows": ("ter", _ter(lambda d: d.update(data=[])), "expected one list of rows for 2026-08"),
    "ter column renamed": ("ter", _ter(lambda d: d["data"][0].update(R_NewCost=d["data"][0].pop("R_BER"))),
                           "new `['R_NewCost']`, gone `['R_BER']`"),
    "ter cut off": ("ter", TER_NEW[:500], "not JSON"),
}


@pytest.mark.parametrize("case", CHANGED)
def test_a_changed_reply_is_an_error_after_three_tries(tmp_path, case):
    check, reply, text = CHANGED[case]
    got, pauses = run(Source(**{check: reply}), tmp_path)
    r = got[{"navall": "amfi_navall", "mfapi": "mfapi", "ter": "amfi_ter"}[check]]
    assert r.status == "error" and text in r.detail and pauses == [ch.PAUSE_S] * 2
    assert [x.status for x in got.values()].count("ok") == 3                     # the other checks are unaffected


def test_one_broken_reply_is_not_a_change(tmp_path):
    got, pauses = run(Source(ter=['{"error": "busy"}', TER_NEW]), tmp_path)
    assert got["amfi_ter"].status == "ok" and pauses == [ch.PAUSE_S]


@pytest.mark.parametrize("reply", [ch.Unreachable("HTTP 503"), "", " \n", "<!DOCTYPE html><title>Access denied</title>"],
                         ids=["503", "empty", "blank", "web page"])
def test_no_data_at_all_is_a_warning(tmp_path, reply):
    for check, key in (("navall", "amfi_navall"), ("mfapi", "mfapi"), ("ter", "amfi_ter")):
        got, pauses = run(Source(**{check: reply}), tmp_path)
        assert got[key].status == "warning" and "Could not be checked" in got[key].detail and pauses == []


def test_text_from_a_source_cannot_address_people_or_break_the_table(tmp_path):
    r = run(Source(navall="@someone | `x`\n"), tmp_path)[0]["amfi_navall"]
    assert "`@someone x `" in r.detail and "|" not in r.detail


def test_fetch_tells_a_moved_address_from_a_server_in_trouble():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code = int(self.path.strip("/"))
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"\xef\xbb\xbfhello world")

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        assert ch.fetch(f"{base}/200") == "hello world" and ch.fetch(f"{base}/200", 8) == "hello"      # 3 bytes are the BOM
        with pytest.raises(ch.Changed, match="no longer exists"):
            ch.fetch(f"{base}/404")
        for code in (403, 429, 503):
            with pytest.raises(ch.Unreachable, match=str(code)):
                ch.fetch(f"{base}/{code}")
    finally:
        server.shutdown()
        server.server_close()
    with pytest.raises(ch.Unreachable):
        ch.fetch(f"{base}/200")                                                  # nothing listens there any more


# ---- the issue ---------------------------------------------------------------------------------
OK, ERR, WARN = (ch.Result("mfapi", s, "x") for s in ("ok", "error", "warning"))
LISTS_MFAPI, LISTS_RELEASE = "<!-- data-health: mfapi -->\ntext", "<!-- data-health: release -->\ntext"


@pytest.mark.parametrize(("result", "open_issue", "action"), [
    (OK, None, "none"), (WARN, None, "none"), (ERR, None, "open"),
    (OK, LISTS_MFAPI, "close"), (ERR, LISTS_MFAPI, "update"),
    (WARN, LISTS_MFAPI, "update"),               # it failed before and could not be checked again: not resolved
    (WARN, LISTS_RELEASE, "close"),              # the issue was about something else, which is fine now
    (OK, "edited by hand", "close"), (ERR, "edited by hand", "update"),
])
def test_what_happens_to_the_issue(result, open_issue, action):
    assert ch.decide([ch.Result("release", "ok", "x"), result], open_issue) == action


def test_the_issue_text_records_what_is_unresolved():
    results = [ch.Result("release", "error", "3 months behind"), ch.Result("mfapi", "warning", "HTTP 503"),
               ch.Result("amfi_ter", "warning", "HTTP 503")]
    title, body = ch.report(results, LISTS_MFAPI, "Checked now.")
    assert title == "Data health: Published release, mfapi.in NAV history"
    assert ch.MARKER.search(body)[1] == "release, mfapi" and "| AMFI expense ratios | warning | HTTP 503 |" in body
    assert ch.unresolved(results, body) == ["release", "mfapi"]                  # the next run reads it back


def test_main_writes_the_report_and_the_step_outputs(tmp_path, monkeypatch, capsys):
    meta, out, rep = tmp_path / "meta.json", tmp_path / "out", tmp_path / "health.md"
    meta.write_text('{"release": "2026-08"}', encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("RUN_URL", "https://example.org/run/1")
    args = ["--report", str(rep), "--open-issue", str(tmp_path / "none.md")]
    assert ch.main(args, today=date(2026, 12, 29), meta=meta, get=Source(), pause=lambda s: None) == 0
    assert out.read_text(encoding="utf-8") == "action=open\ntitle=Data health: Published release\n"
    assert "3 months behind" in rep.read_text(encoding="utf-8") and "example.org/run/1" in rep.read_text(encoding="utf-8")
    assert "-> open" in capsys.readouterr().out
