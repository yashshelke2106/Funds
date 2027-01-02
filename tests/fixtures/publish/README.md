Rows copied from pipeline outputs, never edited (D-008).

- fund.csv, fund_month.csv: UTI Large Cap, SBI Midcap (no August 2026 file) and Tata Small Cap (3 months, not published),
  from the coverage prototype of 2026-12-29. benchmark.csv: two of the six indexes. proxy_check.csv: Oct-2025 and Aug-2026.
- positions.csv: positions.parquet for the two published funds, written as CSV.
- fee_drag.csv, returns_rolling.csv, active_share_monthly.csv: rows of uti_lc and hsbc_lc.
- coverage_universe.csv: the header, three UTI funds, Tata Small Cap, two funds of other houses and one wound-up scheme.
- ter_means.csv: the output of `src.publish.build._ter_means` for the same two funds.

The other inputs of the tests (classification, universe, memo figures) are the files in ../report.
