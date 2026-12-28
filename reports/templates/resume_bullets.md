# Resume bullets

Built only from results the pipeline produced. Re-rendered on every build, so they stay true if the data changes.

- Found that {{n_low}} of {{n_classified}} large-cap funds, holding {{low_aaum_share}}% of assets studied, overlap the Nifty 100 by about two-thirds, yet their regular plans cost {{low_fee_min}}–{{low_fee_max}} percentage points a year more than an index fund: about ₹{{low_cr}} crore a year.
- Recommended disclosing the fee gap rather than dropping the funds: {{n_closet}} of the {{n_low}} still beat the index after fees over 24 months, and only {{n_significant}} of {{n_classified}} excess returns was statistically significant.
- Built the AI-assisted pipeline behind it: 204 monthly portfolio files from {{n_classified}} fund houses, each reconciled to its own stated total, a DuckDB SQL warehouse, 200+ automated tests and a 5-page Power BI dashboard.

## Do not claim

- That closet indexers underperform. In this window they mostly did not.
- That ₹{{low_cr}} crore was "lost" or "saved". It is a fee gap at one quarter's assets.
- That the result is predictive. It covers 12 months of holdings and 24 months of returns.
- Coverage of the whole category by count: {{n_classified}} of {{n_eligible}} eligible funds were classified ({{classified_aaum_share}}% of regular-plan assets).
