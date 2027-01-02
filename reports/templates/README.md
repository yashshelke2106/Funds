# Closet Indexing in Indian Large-Cap Mutual Funds

[![tests](https://github.com/yashshelke2106/Funds/actions/workflows/tests.yml/badge.svg)](https://github.com/yashshelke2106/Funds/actions/workflows/tests.yml)

**Question.** Which SEBI large-cap active funds effectively track the index while charging active fees, and what does that cost investors?

**Audience.** The product and research team at an Indian wealth platform deciding which funds to flag or drop.

**Answer.** [`reports/memo.md`](reports/memo.md): flag {{n_low}} funds, drop none, pause one for new regular-plan money. It is an exercise for a product team, not investment advice.

Everything here is built from public files (AMFI, AMC websites, niftyindices.com). No synthetic or simulated data is used anywhere.

![The website: every fund placed by how much of it is the same as its index](docs/images/website.png)

The website in [`site/`](site/) answers one question per fund: how much of it is just the index, what that costs above an index fund, and whether the difference has paid off. It covers {{cov_publishable}} funds in {{cov_categories}} categories with portfolios, from {{cov_houses}} fund houses ({{cov_houses_beyond}} of them outside large cap). To look at it: `python -m http.server 8000 --directory site`, then open http://localhost:8000.

## Result in five lines

- {{n_low}} of {{n_classified}} funds with portfolios in scope have an active share below {{threshold}} against the Nifty 100. They hold {{low_aaum_share}}% of the group's regular-plan assets.
- Their regular-plan investors pay {{low_fee_min}} to {{low_fee_max}} percentage points a year above a Nifty 100 index fund's regular plan: ₹{{low_cr}} cr a year at Q4 FY26 assets.
- Returns do not settle whether that is worth paying for. After regular-plan fees {{n_closet}} of the {{n_low}} beat the Nifty 100 TRI over 24 months, but {{low_neg12}} of the {{n_low}} trailed it over the latest 12, the months the portfolios cover. Of the {{n_active}} more active funds, {{active_neg24}} trailed over 24 months and {{active_neg12}} over 12.
- One fund, {{flag_fund}}, is below the threshold and behind the index on all {{n_variants}} test variants ({{flag_xs_reg_24}}% a year, regular plan). The shortfall is not statistically significant (t = {{flag_t}}), and neither is any other fund's result once the number of funds tested is allowed for.
- The textbook 60% threshold would label {{n_as_under_060}} of {{n_classified}} funds as closet indexers, which separates almost nothing. The threshold used here is twice what a passive portfolio scores and lies in a gap in the data ([D-057](DECISIONS.md), D-108).

## Wider coverage

The same measure for every diversified equity fund found in the collected files. Compare funds only within a row: the indexes differ in how concentrated they are, so levels do not compare across categories ([D-078](DECISIONS.md)). Figures are 12-month average active shares; fees, returns and labels exist for large-cap funds only.

{{category_table}}

## Run

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.lock                       # exact versions, checked against their hashes
python run_pipeline.py --offline                       # rebuild from the cached raw files, no network (about 3 minutes)
python run_pipeline.py analysis report --offline       # any subset of steps
```

A new month:

```bash
python run_pipeline.py --release 2026-11 refresh       # fetches what it can, lists every file still to download
python run_pipeline.py --release 2026-11 inbox         # identifies, checks and files whatever is in data/inbox
python run_pipeline.py --release 2026-11 publish       # only after all release gates pass
```

[`docs/RUNBOOK.md`](docs/RUNBOOK.md) has every step, what it prints and what to do when it stops. The container (`docker build -t funds .`) runs the same build without a network.

`data/raw/` is not in the repository. `docs/download_checklist.md` lists every file and where it goes. A few of the downloaded workbooks are kept whole under `tests/fixtures/`, because the parsers are tested on files as published. Portfolio files are downloaded by hand from each AMC's site; NAVs and expense ratios are fetched by the pipeline.

## Layout

```
releases/           one small file per study month; every date in the project comes from it
data/reference/     universe, scheme map, ISIN master and changes, survivorship events, title aliases
src/ingest/         AMFI and mfapi readers, one portfolio parser per AMC, TER API fetch and parse
src/quality/        NAV checks, cross-source NAV check, holdings checks
src/warehouse/      builds data/warehouse.duckdb from sql/staging, sql/intermediate, sql/marts; runs sql/tests
src/metrics/        active share, turnover, tracking error, rolling returns, information ratio, fee drag
src/analysis/       threshold sensitivity, classification, passive floors, significance tests, five-year comparison
src/coverage/       active share for every other equity category, measured against that category's index
src/ops/            release files, inbox, status, monthly refresh, release gates
src/publish/        writes site/data/v1 and checks it without the raw data
src/export/         star-schema CSVs for Power BI
src/report/         fills reports/templates/ with the pipeline's numbers
site/, schemas/     the website, its JSON files and their schemas
dashboard/          Power BI project, DAX measures, screenshots
docs/               ARCHITECTURE, RUNBOOK, MARKET_COMPARISON, ROADMAP, download checklist
.github/workflows/  tests, deployment, data health check, weekly run on the newest versions
DECISIONS.md        every judgement call, the alternatives considered, and why
```

The memo, the project overview, the market comparison and this README are generated: each number is a placeholder in `reports/templates/` filled by the `report` step, so the documents cannot quote a figure the pipeline did not produce. The overview's PDF is printed from its page with `npm run overview` in `site/`; a test fails when the page has moved on and the PDF has not.

## Data

| Source | What | Notes |
|---|---|---|
| AMFI `NAVAll.txt` and NAV history | Universe, scheme codes, survivorship snapshot | Universe is derived from AMFI's category headers, not hand-picked. Snapshot pinned for reproducibility. |
| mfapi.in | Daily NAVs by scheme code | Checked against AMFI's official NAV in every build. |
| AMC websites | Monthly portfolio disclosures, {{holdings_start}} to {{window_end}} | {{n_classified}} AMCs, one parser each; formats differ and change mid-window. |
| niftyindices.com | Nifty 100 TRI | Benchmark returns. Its trading calendar is the master calendar. |
| {{index_fund}} | Monthly disclosed portfolio | Proxy for Nifty 100 weights; chosen as the index fund with the lowest tracking error ({{index_te_dir}}% a year). |
| AMFI TER disclosures | Daily expense ratios, both plans | Fetched from AMFI's JSON endpoint; identical to AMFI's Excel exports wherever both were available. |

**Reproducing this.** `data/raw/` is gitignored (AMC portfolio files and AMFI snapshots, about 250 MB), so a fresh clone cannot rebuild the outputs: the one command works where the raw files already are. To reproduce from scratch, re-download every source listed in `data/reference/download_checklist.csv`, which names each expected file and whether it is present. The committed outputs under `reports/`, `docs/` and `data/reference/` are what a reader can check without them.

**Scope.** {{n_universe_active}} large-cap active funds in AMFI; {{n_eligible}} have NAV history covering the window. Portfolios were collected for the largest funds first, up to 95% of category assets, plus two more: {{n_classified}} funds, {{classified_aaum_share}}% of regular-plan assets. The other {{n_not_classified}} have return and fee metrics only and are not classified.

## Method

- **Active share** = 0.5 × Σ |w_fund − w_benchmark| over the union of holdings, on equity weights renormalised to 100% after removing cash, TREPS, debt and options. The main version adds net stock-futures exposure to the underlying stock and spreads index futures across index constituents; an equity-only version is kept for comparison. Reported as the 12-month mean.
- **Tracking error** = standard deviation of daily excess returns over the Nifty 100 TRI × √252.
- **Excess return** = annualised fund return minus annualised TRI return over full 12- and 24-month windows only. Information ratio = excess ÷ tracking error.
- **Significance** = Newey-West t-statistic on daily excess returns, corrected with Benjamini-Hochberg for the {{n_tested}} funds tested. Five-year returns are compared with the {{long_comparator}}, which has existed that long, because the index values held do not go back five years.
- **Turnover proxy** = 0.5 × Σ |w_t − w_t−1| between consecutive months. It includes price drift.
- **Fee drag** = daily TER of the active fund's regular plan minus the index fund's regular plan, accrued over the window; in ₹ per ₹1 lakh and in ₹ crore a year at Jan to Mar 2026 average assets.
- **Other categories** use the same formula against the portfolio of an index fund that tracks the category's own index. Two indexes without such a fund are built from their parts.
- **Classification.** Truly active: active share ≥ {{threshold}}. Closet: below {{threshold}}. Closet and underperforming: below {{threshold}} and regular-plan 24-month excess below zero.
- **Why {{threshold}}.** SEBI lets a large-cap fund hold 20% outside the top 100 stocks. A passive portfolio that did so would score {{floor_sleeve}}, and a Nifty 50 ETF scores {{floor_n50}} against the Nifty 100, so {{threshold}} is about twice the passive level. No fund scores between {{band_low}} ({{band_low_fund}}) and {{band_high}} ({{band_high_fund}}), so any threshold in that gap gives the same groups. Two wider gaps lie higher up, but they set apart only one or two funds.

## Robustness

Three thresholds × two weight definitions × five underperformance tests = {{n_variants}} variants. Results for the main weight definition ({{equity_only_note}}):

{{sensitivity_table}}

{{n_agree_all}} of {{n_classified}} funds keep their label in all {{n_variants}} variants; {{n_agree_main_threshold}} keep it in all {{n_variants_main_threshold}} variants at the main threshold. The classification is sensitive to the performance window: on the latest 12 months it is {{sens_040_12m}}.

## Data quality

Enforced in the build. Failures stop the pipeline; flags are written to `data/quality/` with counts and weights. Nothing is silently dropped.

- Every holding maps to an ISIN, or is listed with its weight.
- Each fund-month's holdings reconcile to the file's own stated total; equity weights sum to 100% after renormalisation.
- No duplicate (fund, month, ISIN) rows.
- NAVs: no gap over 5 weekdays, no non-positive values, daily moves over ±10% flagged; mfapi NAVs must equal AMFI's.
- SQL tests in `sql/tests/` return violating rows; each has a test proving it can fail.
- Metric functions are tested against examples worked by hand, and with generated inputs for the rules that must always hold. Fixtures are verbatim excerpts of real files.
- The {{n_classified}} large-cap funds are measured twice, by separate code. The build stops if the two differ.
- Nine release gates decide whether a build may be published. They hash the raw files, the code and the outputs again, so an edit made after the build is noticed. A gate that cannot be evaluated fails.

## Limitations

1. **Benchmark proxy.** Index weights come from an index fund's disclosed portfolio, not NSE's constituent file. Independent index funds that track the same index differ by at most {{proxy_gap_max}} percentage points of active share. Every large-cap fund is measured against the Nifty 100 even where it states the BSE 100 as its benchmark.
2. **Disclosure lag and snapshots.** Portfolios are month-end snapshots published by the 10th of the next month. Month M's portfolio is treated as known only from the 11th of M+1. Trading inside a month, and any month-end window dressing, cannot be seen.
3. **Survivorship.** {{surv_present}} large-cap scheme codes existed at the start of the window and still exist; none closed or merged. {{surv_new}} codes are new launches or legacy plan codes. A scheme launched and closed inside the window would be invisible.
4. **Scope and selection.** 12 months of portfolios and 24 months of returns. {{n_not_classified}} smaller funds are unclassified, and smaller funds may be more active, so a count of closet indexers is biased upward; asset-weighted figures are the ones to quote. The {{n_classified}} were chosen by assets in January to March 2026, inside the return window, which favours funds that had done well: {{known_neg24}} of the {{n_classified}} trailed the index over 24 months, against {{nc_neg24}} of the {{n_not_classified}} left out.
5. **Statistical power.** With {{n_obs}} daily returns, one of {{n_tested}} regular plans passes a 5% test on its own ({{raw_significant_funds}}, t = {{raw_significant_t}}) and {{n_significant_raw_direct}} direct plans do, which is about what chance alone would give, and none passes after correction. Over five years, {{long_sig}} of {{long_n}} does ({{long_sig_funds}}). The five-year comparison is with the {{long_comparator}}, whose regular plan itself trails the index by about {{long_lag}} points a year, and funds that closed before the study are missing from it. S&P's SPIVA scorecard counts closed funds and uses a broader index: 85% of large-cap funds trailed it over five years ([market comparison](docs/MARKET_COMPARISON.md)). Nothing here tests whether low active share predicts future returns.
6. **Fees.** Rupee totals use one quarter of average assets and simple accrual, and compare with one index fund's regular plan. They are fees paid above an index fund, not losses.
7. **Derivatives.** Futures are looked through; options are excluded because their exposure cannot be derived from month-end files.
8. **Hand downloads.** AMCs publish portfolios on their own sites in their own formats, so a new month needs about 18 files collected by hand. {{cov_not_covered}} equity funds in the covered categories are missing: {{cov_missing_other}} because no file of their fund house has been collected, and {{cov_missing_same}} because only the large-cap fund's file has ({{cov_part_houses}} houses).
9. **Calendar.** NAV gap checks count weekdays, not exchange trading days.

## Documents

- [`reports/memo.md`](reports/memo.md): the recommendation, in two pages.
- [`reports/Closet_Indexing_Project_Overview.pdf`](reports/Closet_Indexing_Project_Overview.pdf): the study in eleven slides, with charts.
- [`DECISIONS.md`](DECISIONS.md): every judgement call, including the mistakes found and corrected.
- [`docs/MARKET_COMPARISON.md`](docs/MARKET_COMPARISON.md): what already exists, where it is better, and what this adds.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): how the parts fit together and why there is no server.
- [`docs/RUNBOOK.md`](docs/RUNBOOK.md): the monthly refresh, step by step.
- [`dashboard/README.md`](dashboard/README.md): Power BI model, measures and page layout.
