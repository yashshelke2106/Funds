# How it works

One maintainer, one release a month, no server. The pipeline turns public files into tables, checks them, and writes the JSON files that the website reads. Reasons and rejected alternatives are in [`DECISIONS.md`](../DECISIONS.md); the numbers below point there.

```mermaid
flowchart LR
  subgraph pc["Maintainer's computer"]
    src["AMFI, mfapi.in, fund houses, NSE Indices"] --> raw[("data/raw<br>never published")]
    raw --> ingest["ingest and quality checks"]
    ingest --> db[("DuckDB<br>staging, intermediate, marts")]
    db --> metrics["metrics and analysis"]
    raw --> coverage["coverage: every other category"]
    metrics --> gates{"9 release gates"}
    coverage --> gates
    gates -- all pass --> bundle["site/data/v1<br>JSON with schemas and hashes"]
  end
  bundle -- git push --> ci["GitHub: lint, tests on Linux and Windows,<br>licence guard, bundle check, browser tests"]
  ci -- main, all passed --> site["GitHub Pages"]
  site -. weekly .-> health["data health check: one GitHub issue"]
```

## Where things run, and why

| Part | Runs on | Why there |
|---|---|---|
| Downloads, build, release gates | The maintainer's computer | The raw files are other people's and the index levels are licensed (D-095, D-098, D-111) |
| Tests, publishing | GitHub Actions | They need only what is in the repository (D-103) |
| Website and API | Static files on GitHub Pages | The data changes once a month, so there is nothing for a server to do (D-095) |

## A release

`releases/2026-08.toml` names the month, the window lengths and the two AMFI snapshots. Every date in the project comes from it (D-079). `--release 2026-08` rebuilds that month even after newer files have arrived: prices, index values and portfolios outside its window are ignored.

## How one figure travels

UTI Large Cap Fund, share of the portfolio that is the same as the Nifty 100:

1. `src/ingest/parsers/uti.py` describes UTI's workbook; the shared walker reads each holding and reconciles the equity total to the one printed in the file.
2. `sql/` turns holdings into weights: equity, plus stock futures on the share behind them, plus index futures spread over the index.
3. `src/metrics/compute.py` calculates active share against the index fund's portfolio of the same month.
4. `src/coverage/` measures the same fund again from the raw file, with separate code. The build stops if the two differ (D-077).
5. `src/publish/build.py` writes `funds/uti-large-cap.json` with the name of the file and sheet. `src/publish/verify.py` recalculates the figure from the published holdings.
6. The page shows it, and links to the JSON.

## What stops a wrong figure

| Layer | Example of what it catches |
|---|---|
| Parser | A layout that changed; a total that does not match the holdings; a sheet dated another month |
| SQL checks, `sql/tests/` | Duplicate rows; weights that do not add up to 1; a portfolio used before its disclosure date |
| Two measurements | An error in either calculation. It found four (D-107) |
| Build record, `data/ops/` | A raw file replaced while the build ran; a table or the code edited afterwards (D-110) |
| Release gates, `python run_pipeline.py gates` | A missing fund-month, stale prices, a label that flipped, an older month about to replace a newer one |
| Bundle check, `python -m src.publish.verify` | Files that disagree with each other; licensed data in a published file; data made by older code |
| Checks on the prose, `check_wording` in `src/report/numbers.py` | A sentence whose figures would refill correctly but which is no longer true (D-108) |
| GitHub | A change that breaks a test, on Linux or Windows; a deployment that did not arrive |

## When something fails

| Failure | What happens |
|---|---|
| A build step fails | The run stops, `data/ops/run.json` names the step, and gate G1 keeps the build from being published |
| A source is down | Cached files are used where they are complete. Otherwise `status` names what is missing |
| A source changes its format | The reader stops with the header it found. The weekly health check usually reports it first |
| A new month is late | Every page says how many months are due, and the health check opens an issue |
| A bad release is published | Revert the commit. The site goes back to the previous bundle |

## Extending it

- **Another fund house.** Look at a real file, add `src/ingest/parsers/<name>.py` (a small configuration, no new walker), and add a test on a verbatim excerpt. Its large-cap fund joins the headline group by itself, and its other funds join the wider coverage.
- **A renamed fund.** One row in `data/reference/title_aliases.csv` with the evidence (D-106).
- **Another category.** An entry in `src/coverage/universe.py` naming the category and its index, and the portfolio of a fund that tracks that index.

## Deliberately absent

A database server, user accounts, a web framework, and scrapers for fund-house sites. AMFI has no central copy of the portfolio files, and seventeen scrapers for sites that change their layout would need more upkeep than eighteen downloads a month (D-087).
