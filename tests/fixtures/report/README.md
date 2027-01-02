Verbatim copies of pipeline outputs from the run of 2026-10-03 (D-008: rows copied, never edited).

- analysis/*.csv, metrics/fund_summary.csv, reference/*.csv: whole files.
- metrics/returns_rolling.csv: the header and the 24-month rows ending 2026-08-31 (76 of 3,648 rows).
- analysis/inference.csv, analysis/long_window.csv, coverage/fund.csv, coverage/benchmark.csv,
  reference/coverage_universe.csv: whole files from the run of 2026-12-30.
- coverage/proxy_check.csv: the header and the 30 rows with the largest differences (of 794), same run.

The expected values in tests/test_report.py were worked by hand from these files.
