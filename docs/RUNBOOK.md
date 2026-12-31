# Runbook: monthly refresh

**Owner:** Yash | **Frequency:** monthly, from the 12th | **Last updated:** 31 December 2026 | **Last run:** never on a new month. The first will be 2026-11. The commands that need no network were rehearsed on 2026-08; the live downloads from AMFI and mfapi.in were not.

## Purpose

Add a month to the study and publish it. The examples use November 2026: replace `2026-11` with the month you are adding. A release always covers the 12 months of portfolios and 24 months of returns that end in that month, so skipping months is fine, but every portfolio in the 12-month window must be on disk.

## Before you start

- [ ] The project folder that holds `data/raw`. A fresh clone cannot build.
- [ ] Python 3.12 and the locked packages: `pip install -r requirements.lock`
- [ ] `git status` is clean. If Power BI Desktop has saved into `dashboard/`, put that save aside first, or the build stops at `export`: `git stash push -u -m "Power BI Desktop save" -- dashboard`
- [ ] The month has ended and it is at least the 12th of the next one.

## Steps

Commands are for PowerShell, from the project folder.

### 1. Start the release and fetch what can be fetched

```powershell
python run_pipeline.py --release 2026-11 refresh
```

**Expected:** `releases/2026-11.toml` is created. The fund list, prices and expense ratios are fetched, with a pause between requests, so the first run takes a while. Then comes a list of sources marked `ok` or `GAP`, and numbered actions. It ends with `Not built: data is missing`.
**If it fails:** `cannot start yet` means AMFI has no large-cap prices after the month end; wait a day. `mfapi.in is behind AMFI` means the same for one fund; run it again tomorrow. After a network error, run it again: whatever arrived is kept.

### 2. Download the files it lists

- **Portfolios.** Open the AMFI page it prints, choose *Monthly Portfolio Disclosure*, then the fund house. About 18 files per month: 54 for September to November 2026.
- **Nifty 100 TRI.** niftyindices.com, Historical Data, *Total Returns Index* (not the price index), NIFTY 100, with the dates it prints.

Save everything in `data\inbox`. File names do not matter, and an unpacked folder is fine.

**If a fund house is late:** build without it is not possible (gate G3). Wait, or publish the month before.

### 3. File the downloads

```powershell
python run_pipeline.py --release 2026-11 inbox --dry-run
python run_pipeline.py --release 2026-11 inbox
```

**Expected:** one line per file. `filed` files move to `data\raw`; `duplicate` files were already there.
**If it says something else:**

| Outcome | Meaning | Do |
|---|---|---|
| `failed_validation` | Damaged, incomplete, not a month-end, or the holdings do not add up to the file's own total | Download it again. If it fails twice, the layout changed: see Troubleshooting |
| `not_recognised` | No study fund is named in it | Check that it is the monthly portfolio, not a factsheet. If the fund was renamed, add a row to `data\reference\title_aliases.csv` |
| `out_of_window` | A month this release does not use | Leave it, or delete it from the inbox |
| `conflict` | A different file is filed for that fund and month | Compare the two. To use the new one, run the command it prints; the old one goes to `data\raw\_archive` |
| `not_finished` | Another program has the file open | Close it in Excel and run the command again |

### 4. Build and check

```powershell
python run_pipeline.py --release 2026-11 refresh
```

**Expected:** every source `ok`, then every build step, then nine gates and `PASS`. `warn` is allowed but must be read.
**If a gate fails:** its line says which fund and month. Fix that and run the same command again. Do not change a gate to get past it.

Read G9. It names every fund that changed label or moved by more than 0.05. A change that size is usually a real trade or a new futures position, sometimes a misread file: open that fund's workbook and check its largest holdings.

### 5. Publish

```powershell
python run_pipeline.py --release 2026-11 publish
python -m http.server 8000 --directory site
```

Open http://localhost:8000. Look at the home page, one large-cap fund, one fund named by G9, and *Method and data*.

```powershell
git switch -c release-2026-11
git add releases data/reference docs/download_checklist.md dashboard site/data
git commit -m "Release 2026-11"
git push -u origin release-2026-11
```

Open a pull request. When the checks are green, merge it. The site updates by itself if GitHub Pages is on.

**Expected:** the *deploy* run on GitHub ends with `serves release 2026-11`.

## Check that it worked

- [ ] The site says `Portfolios of November 2026`, and the notice about newer months is gone.
- [ ] *Method and data*, Checks: 9 of 9 passed.
- [ ] The memo and README still describe release 2026-08. That is intended (D-096): their sentences were written for that month. To move them, rewrite `reports/templates/`, change `MEMO_RELEASE` in `src/report/numbers.py` and add a line to `DECISIONS.md`.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `definition exists: Power BI Desktop has saved the report` | A save from Desktop in `dashboard/` | The `git stash` command under *Before you start* |
| `FormatChangedError` | AMFI changed a file's header | Compare the header it prints with `src/ingest/amfi.py` |
| One fund house fails on every file | New workbook layout | Open the file, compare it with the notes at the top of `src/ingest/parsers/<name>.py`, change the settings there, and add a test on an excerpt |
| `Two files are filed for ...` | The same fund and month under two names | Move the wrong one to `data\raw\_archive`, as printed |
| G1: inputs changed since the build | A file arrived after the build | Run step 4 again |
| G8: V1 funds do not match | The two measurements of a large-cap fund differ | Do not publish. One of the two calculations is wrong for that file |

## Undo

- **Before publishing:** delete `releases/2026-11.toml`. Files in `data\raw` can stay; the older release ignores them.
- **After publishing:** revert the merge on GitHub. The site goes back to the previous month.
- **A replaced file:** the earlier one is in `data\raw\_archive\replaced_<date>`.

## Known limits

- Rupee totals keep using AMFI's average assets for January to March 2026. A newer quarter needs a new file in `data/raw/aum` and changes to the column names that carry the quarter.
- If the index fund with the lowest tracking error changes, `status` asks for the new fund's portfolios for all 12 months.
- GitHub switches off scheduled workflows in a public repository after 60 days without a commit. A monthly release keeps them on.

## Optional: a reminder

`powershell -ExecutionPolicy Bypass -File scripts\schedule_refresh.ps1` adds a Windows task that writes the list of missing files to `data\ops\status.txt` on the 12th of each month. It only reads. Not yet tested on Windows itself.

## History

| Release | Date | Run by | Notes |
|---|---|---|---|
| 2026-08 | 31 December 2026 | Claude, in a copy of the project | Full rebuild from the raw files. All gates passed |
