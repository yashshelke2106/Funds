"""Single source of truth for paths, study window and source URLs.

Every date that defines the study comes from one release file, releases/<YYYY-MM>.toml, read here.
Choose the release with `python run_pipeline.py --release 2026-11 ...` (or the environment variable
CLOSET_RELEASE); the default is the newest file. See DECISIONS.md D-003 / D-004 for rationale.
"""
from __future__ import annotations

from pathlib import Path

from src.ops import release as _release

ROOT = Path(__file__).resolve().parents[1]

DATA = ROOT / "data"
RAW = DATA / "raw"
RAW_AMFI = RAW / "amfi"
RAW_NAV = RAW / "nav"
RAW_PORTFOLIOS = RAW / "portfolios"
RAW_TER = RAW / "ter"
RAW_BENCHMARK = RAW / "benchmark"
RAW_ARCHIVE = RAW / "_archive"          # replaced or rejected downloads; never read by the build (D-033)
RAW_MANIFEST = RAW / "manifest.jsonl"   # one line per file the inbox handled
INBOX = DATA / "inbox"                  # drop downloads here, any name
REFERENCE = DATA / "reference"
INTERIM = DATA / "interim"
QUALITY = DATA / "quality"
OPS = DATA / "ops"                      # run log, gate results, input hashes
DOCS = ROOT / "docs"
RELEASES = ROOT / "releases"

# ---- Study window (D-003), derived from the release file --------------------
_r = _release.current(RELEASES)
RELEASE = _r.as_of                      # '2026-08': the last holdings month, and the name of the release
RELEASE_FILE = RELEASES / f"{RELEASE}.toml"
# Returns and fees: 24 complete calendar months.
WINDOW_START = _r.window_start
WINDOW_END = _r.window_end
# Portfolio disclosures are ingested only for the last 12 months (D-011).
# NAV-based metrics (TE, returns, IR) still use the full 24-month window.
HOLDINGS_START = _r.holdings_start
# NAV history starts 12 months earlier so rolling-12m tracking error is
# defined for every month of the holdings window (D-004).
NAV_START = _r.nav_start
# First day on/after WINDOW_START with large-cap NAVs, used for the survivorship snapshot.
SURVIVORSHIP_SNAPSHOT_DATE = _r.survivorship_snapshot
# Pinned AMFI NAVAll snapshot (D-047). The universe and the mfapi-vs-AMFI cross-check read
# data/raw/amfi/NAVAll_<this date>.txt, never "whatever was downloaded last". The nav step refetches a
# scheme whose cached mfapi history ends before it, and trims later NAVs, so an old release rebuilds the same.
NAVALL_SNAPSHOT_DATE = _r.navall_snapshot

# ---- Sources ---------------------------------------------------------------
AMFI_NAVALL_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"
AMFI_HISTORY_URL = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx?frmdt={d}"
MFAPI_URL = "https://api.mfapi.in/mf/{code}"
# AMFI TER JSON API (D-049): the endpoint behind amfiindia.com/ter-of-mf-schemes.
AMFI_TER_API_URL = "https://www.amfiindia.com/api/populate-te-rdata-revised"
AMFI_MF_LIST_URL = "https://www.amfiindia.com/api/populate-mf"
# AMFI's directory of fund houses' own portfolio pages (checked in a browser 2026-12-29). It hosts no files itself.
AMFI_PORTFOLIO_PAGE = "https://www.amfiindia.com/online-center/portfolio-disclosure"
RAW_TER_API = RAW_TER / "api"
TER_API_SLEEP_S = 1.5   # pause after every call; backoff between retries is 1.5 x 2^attempt
TER_API_RETRIES = 5
# Seen 2026-09-29: after a few hundred calls the server stops answering (no body at all, nothing in
# _rejected/), rather than returning junk. A normal reply takes ~2 s, so a 20 s timeout detects a stall
# without the 60 s-per-attempt cost of the generic HTTP_TIMEOUT_S; after a request fails every retry,
# the fetch cools down so the server's limit can reset before the next request.
TER_API_TIMEOUT_S = 20
TER_API_COOLDOWN_S = 180

HTTP_TIMEOUT_S = 60
HTTP_RETRIES = 3
HTTP_SLEEP_S = 0.5  # politeness delay between mfapi calls

# ---- Quality thresholds (project brief) ------------------------------------
NAV_MAX_GAP_WEEKDAYS = 5
NAV_MAX_ABS_DAILY_MOVE = 0.10


def ensure_dirs() -> None:
    for p in (RAW_AMFI, RAW_NAV, RAW_PORTFOLIOS, RAW_TER, RAW_BENCHMARK,
              REFERENCE, INTERIM, QUALITY, INBOX, OPS):
        p.mkdir(parents=True, exist_ok=True)
