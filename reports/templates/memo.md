# Closet indexing in Indian large-cap funds: flag ten, drop none

**To:** Product and research team · **Decision:** which large-cap active funds to flag or drop from recommendations

**Data:** {{n_classified}} funds holding {{classified_aaum_share}}% of the category's regular-plan assets; monthly portfolios {{holdings_start}} to {{window_end}}; daily NAVs and expense ratios {{window_start}} to {{window_end}}

## Recommendation

**Drop no fund for low active share. Flag the {{n_low}} funds below {{threshold}} by showing the index-fund alternative and the fee gap, and take one of them, {{flag_fund}}, off the default list for new regular-plan money until a review in six months.**

This is not a sell call: the evidence does not support exits, and their costs were not measured. It is an exercise for a product team, not investment advice.

## What the data shows

1. **Most large-cap money sits in portfolios that are about two-thirds index.** Active share against the Nifty 100 runs from {{as_min}} ({{as_min_fund}}) to {{as_max}} ({{as_max_fund}}). The {{n_low}} funds below {{threshold}} hold {{low_aaum_share}}% of the group's regular-plan assets (₹{{low_aaum_cr}} cr). A Nifty 50 ETF scores {{floor_n50}}.
2. **The fee for that exposure is certain.** Regular-plan investors in the {{n_low}} pay {{low_fee_min}} to {{low_fee_max}} percentage points a year (mean {{low_fee_mean}}) above a Nifty 100 index fund's regular plan: about ₹{{low_rs_lakh}} per ₹1 lakh over two years, and ₹{{low_cr}} cr a year at Q4 FY26 assets.
3. **Returns do not settle it, because the answer changes with the window.** After regular-plan fees, {{n_closet}} of the {{n_low}} beat the Nifty 100 TRI over 24 months, and {{active_neg24}} of the {{n_active}} more active funds trailed it. Over the latest 12, which the portfolios cover, {{low_neg12}} of the {{n_low}} trailed it, against {{active_neg12}} of the {{n_active}}.
4. **Two years cannot separate skill from noise.** One fund passes the usual 5% test ({{raw_significant_funds}}, t = {{raw_significant_t}}); corrected for testing {{n_tested}} funds, none does. Over five years {{long_pos}} of {{long_n}} funds beat the {{long_comparator}}'s regular plan, which trails the index by about {{long_lag}} points a year; allowing for that, {{long_pos_after_lag}} are ahead, and only {{long_sig_funds}}, one of the {{n_low}}, by more than chance. Closed funds are missing there: S&P's [SPIVA scorecard](https://www.spglobal.com/spdji/en/documents/spiva/spiva-india-scorecard-mid-year-2026.pdf), which counts them and uses a broader index, puts 85% behind.

## Why {{flag_fund}} is treated differently

One rule for every fund: pause one that is below {{threshold}} **and** behind the index after fees over both 24 and 12 months. Only {{flag_fund}} meets it. Its regular plan returned {{flag_xs_reg_24}}% a year against the TRI over 24 months, {{flag_rank_phrase}}, and {{flag_xs_reg_12}}% over 12. It keeps that label in all {{n_variants}} combinations of threshold, weights and performance measure. Investors pay {{flag_fee_gap}} points a year above the index fund (₹{{flag_cr}} cr a year on ₹{{flag_aaum_cr}} cr) for a portfolio that overlaps the index by {{flag_overlap}}%.

What speaks against singling it out:

- The shortfall is **not statistically significant** (t = {{flag_t}}).
- Costs explain it. The regular plan charges {{flag_ter}}% a year; before that the fund was {{flag_before_ter}} points ahead of the index. Half of the shortfall is the regular plan's extra cost over the direct plan, also behind ({{flag_xs_dir_24}}%).
- Others lag too. It trailed in {{flag_neg12_windows}} of {{flag_n_windows}} rolling 12-month windows, {{often_behind}}, both above {{threshold}}. Of the funds left out, {{nc_worse}} did worse over 24 months.

The case is an asymmetry: the fee is certain, the fund lagged in both windows, and pausing is cheap to reverse. Proof is not the test, because no fund here passes it.

## What this does not tell you

- **It describes; it does not forecast.** Nothing here shows that low active share predicts underperformance.
- **The threshold is a judgement.** No fund scores between {{band_low}} and {{band_high}}, so any threshold in that gap gives the same groups. Two wider gaps higher up set apart only one or two funds. The textbook 0.60 would label {{n_as_under_060}} of {{n_classified}}.
- **Benchmark weights are a proxy:** the {{index_fund}}'s disclosed portfolio, not NSE's weights. Funds tracking one index differ by at most {{proxy_gap_max}} points. Some funds name the BSE 100 instead.
- **The {{n_classified}} funds were picked by size** in January to March 2026, inside the return window, which favours funds that had done well: {{known_neg24}} trailed the TRI over 24 months, against {{nc_neg24}} of the {{n_not_classified}} left out. Do not flag those {{n_not_classified}}: their portfolios were not collected.
- **Rupee totals** use one quarter of assets and simple accrual. They are fees paid above an index fund, not money lost.
- **Timing.** Month-end portfolios are treated as known from the 11th of the next month. No large-cap scheme closed or merged in the 24 months.

## Next steps

1. Add the fee gap and the index alternative to the {{n_low}} fund pages; pause {{flag_fund}} for new money.
2. Re-run in March 2027, with 18 months of portfolios and 30 of returns. Reinstate it if its 24-month regular-plan return is ahead of the index fund's.

## Fund-level results

{{fund_table}}

Active share: 12-month mean against the Nifty 100 proxy, futures included. Fee gap: regular plan minus the {{index_fund}} regular plan (mean TER {{index_ter_reg}}%). Excess: annualised regular-plan return minus the Nifty 100 TRI ({{bench_ret_24}}% a year over the window); the index fund's own regular plan trailed it by {{index_lag_reg}}%. t-stat: Newey-West, on {{n_obs}} daily excess returns. Methods: `README.md`; every judgement call: `DECISIONS.md`.
