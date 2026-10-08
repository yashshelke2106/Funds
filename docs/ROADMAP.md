# Roadmap after v1

Ordered by how much each item strengthens the project. A step is done only when its "Done when" line is true. Every judgement call goes in DECISIONS.md. No number goes in a document unless the pipeline produced it.

## Priority 0 - close v1 (do first, about half a day)

| # | Task | Owner | Done when |
|---|------|-------|-----------|
| 0.1 | Take the 5 dashboard screenshots into `dashboard/screenshots/` (01_answer, 02_scatter, 03_fund_detail, 04_robustness, 05_method) | You | 5 PNGs committed |
| 0.2 | Rewrite interview question 15 in your own words in `reports/templates/interview_defense.md`, then `python run_pipeline.py report` | You | `docs/interview_defense.md` regenerated, you can answer all 15 unprompted |
| 0.3 | Clean rebuild: delete derived outputs and `data/warehouse.duckdb`, run `python run_pipeline.py` | Claude + you | One command passes end to end, all tests green |
| 0.4 | Read `README.md` and `reports/memo.md` in full for scope wording (17 funds, 95.6% of assets) | Claude + you | No stale 15-fund wording |
| 0.5 | Decide whether `closet_indexing.pbix` and the overview PDF are committed | You | Decision recorded |

## Priority 1 - widen scope: the 15 funds without holdings (biggest weakness)

Why first: 17 of 32 funds by count; the memo says small funds are often more active, so the closet count is biased upward.

| Step | What | Done when |
|------|------|-----------|
| 1.1 | Rank the 15 funds by regular-plan AAUM (data/powerbi/dim_fund.csv) and fix the order, largest first | Order written in DECISIONS.md |
| 1.2 | You: download Sep-2025 to Aug-2026 portfolios for the first 3-5 funds; paste or attach one sample file per AMC | Samples received |
| 1.3 | Claude: one parser per AMC plus tests, run existing quality checks (ISIN mapping, weight sums, duplicates) | Quality tests pass for each new fund |
| 1.4 | Re-run pipeline; check whether any of the 17 existing classifications change and whether the 0.40 gap still holds | Stable-band check reported |
| 1.5 | Repeat in batches until all 15 are in, or stop and document why a fund cannot be obtained | Coverage by count reported next to coverage by assets |

Stop rule: if a source format is unusable, say so and leave the fund out. Never fill gaps with estimates.

## Priority 2 - monthly refresh (starts when Sep-2026 portfolios appear, around mid-October)

1. Download the new month's files for every fund. 2. Run `python run_pipeline.py`. 3. Review the quality log. 4. Compare the classification with last month and note any fund that changes class. 5. Rebuild the dashboard export and save a new .pbix. 6. Add a dated line to DECISIONS.md.
Done when: a one-page RUNBOOK explains these steps and one refresh has been run from it.

## Priority 3 - better benchmark weights (removes the proxy limitation)

Needs: actual Nifty 100 constituent weights by month from NSE factsheets. Compare active share against the index-fund proxy for the same months. Done when: the difference between the two is reported, and the limitation text is updated with that number.

## Priority 4 - does active share predict anything? (needs more data)

Test whether a fund's active share in one period predicts excess return in the next, with the proper lag. Not meaningful before about 18-24 months of holdings, so earliest realistic start is around March 2027 (the memo's own review date). Done when: result reported with its uncertainty, including a null result.

## Priority 5 - cost of switching

Add assumptions for exit load and tax to turn "fee gap" into a net switching cost for a typical holding period. Needs scheme exit-load terms from factsheets. Done when: the memo states the break-even holding period, with assumptions listed.

## Not planned

More thresholds, more tracking-error windows, more metrics. The sensitivity work is already thorough; the weak point is data coverage.
