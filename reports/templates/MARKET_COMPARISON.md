# How this compares with what already exists

Checked from 29 to 31 December 2026. Figures about this project come from the pipeline. Figures about others come from the pages linked at the end, and may have changed since.

## Where others are ahead

| What | Who does it | What they have | What this project has |
|---|---|---|---|
| Funds covered | Zerodha Varsity, 19 Dec 2026 | Active share for 186 equity funds in five categories | {{cov_publishable}} funds in {{cov_categories}} categories |
| Averages over years | PrimeInvestor, July 2025 | Active share for five categories, averaged over four years, with a spreadsheet | 12 months |
| Fresh data | Zerodha Varsity | Portfolios as of November 2026 | Portfolios to {{cov_latest_month}} |
| Automatic collection | Scripbook | Collects fund-house files on the 12th of each month and rescans daily for late ones | Prices and expense ratios are collected automatically. Portfolio files are downloaded by hand, then identified, checked and filed automatically |
| Returns with closed funds counted | S&P Dow Jones Indices, SPIVA India, mid-year 2026 | Every large-cap fund that existed at the start of each period, closed ones included. 85% trailed the S&P India LargeMidCap over five years, 74% over ten | Closed funds are missing from the five-year comparison, and an index fund on the Nifty 100 is an easier hurdle |
| Length of the return test | D. Mhadeshwar, public GitHub project | 26 large-cap funds, 166 months, two-factor regression | {{n_eligible}} large-cap funds over 24 months against the index, and {{long_n}} of them over five years against an index fund |
| Fees and returns for every fund | Tickertape | A screener over the whole market by expense ratio, past return and fund size | Large cap only. Other categories have portfolio measures only |
| Overlap between any two funds | AdvisorKhoj, Dezerv, sharpely | Any two schemes | Any funds in this set, up to three at a time |

The main finding is not new either. Zerodha Varsity also reports that most large-cap funds have an active share of 30% to 50%, and that a low figure has not meant poor returns.

## Do the figures agree?

Where a published figure can be compared, it does, although the periods differ. Active share against the Nifty 100:

| Large-cap fund | PrimeInvestor, average of four years to June 2025 | This project, average of 12 months to {{window_end}} |
|---|---:|---:|
| Canara Robeco (lowest in both) | 0.33 | {{as_canara_robeco_lc}} |
| Franklin India | 0.51 | {{as_franklin_templeton_lc}} |
| DSP | 0.61 | {{as_dsp_lc}} |
| Average of the funds measured | 0.42 | {{as_mean}} |

The returns do not agree with SPIVA at first sight: here {{long_pos_after_lag}} of {{long_n}} large-cap funds are ahead over five years, there 15% are. Three things differ. SPIVA counts funds that closed or merged as behind (28 of its 33 funds survived the five years). Its index includes mid caps, while large-cap funds must keep 80% in the 100 largest companies. And it ends two months earlier. For the question "did the average large-cap investor beat the index", SPIVA is the better source.

## What this project adds

I did not find these in the sources below.

- **What the difference costs, fund by fund.** Daily expense ratios give each large-cap fund's gap above an index fund, in percentage points and in rupees, not a category average.
- **Futures counted as holdings.** A fund that holds index or stock futures owns that exposure. Leaving index futures out makes a fund look more active than it is.
- **Every figure can be traced.** Each fund-month is reconciled to the totals printed in the fund house's own file, and the site names the file. A fund-month that does not add up is left out and listed with the reason. So far all {{cov_ok_months}} add up.
- **A threshold with a reason.** The usual 60% line would label {{n_as_under_060}} of {{n_classified}} large-cap funds, so it separates almost nothing. The line used here is twice what a passive portfolio scores under SEBI's rule for large-cap funds, and lies in a gap in the data.
- **The size of the main assumption.** Index weights come from an index fund's portfolio. Independent index funds tracking the same index differ from each other by at most {{proxy_gap_max}} percentage points of active share.
- **Open code, tests and a decision log.** Anyone can check a figure or disagree with a choice.

## What is still missing

1. **Fees and returns outside large cap.** The same public sources have the price and expense-ratio history, but the pipeline does not fetch it yet.
2. **Hand downloads.** AMFI lists every fund house's disclosure page but does not host the files, so there is no single place to collect them from.
3. **{{cov_not_covered}} diversified equity funds** in the same categories: {{cov_missing_other}} from fund houses of which no file has been collected, and {{cov_missing_same}} from {{cov_part_houses}} houses of which only the large-cap fund's file has.
4. **A forecast.** Nothing here shows that active share predicts returns. That needs at least 18 to 24 months of portfolios.
5. **Index weights from NSE.** The exact weights are licensed data.

## If this became a public service

This is a portfolio project. The website reports measurements and recommends nothing. The memo does recommend what a platform's product team could do about named funds; it is an exercise, not advice to investors. Two rules would need professional advice before turning it into a service that recommends funds:

- **Registration.** SEBI requires registration for people who publish research or recommendations on securities, with some exemptions.
- **Index data.** NSE Indices requires a licence to use or distribute its index data. This project publishes derived figures only, never index levels.

## Sources

- Zerodha Varsity, [How much of your mutual fund is actually 'active'?](https://zerodhavarsity.substack.com/p/how-much-of-your-mutual-fund-is-actually), 19 December 2026
- Scripbook, [AMFI monthly portfolio disclosures, explained](https://scripbook.com/learn/amfi-monthly-disclosures/)
- D. Mhadeshwar, [Indian-Mutual-Fund-Closet-Index](https://github.com/dhruvkmhadeshwar-web/Indian-Mutual-Fund-Closet-Index)
- S&P Dow Jones Indices, [SPIVA India Scorecard, mid-year 2026](https://www.spglobal.com/spdji/en/documents/spiva/spiva-india-scorecard-mid-year-2026.pdf)
- PrimeInvestor, [Does your fund manager's bold and active calls matter?](https://primeinvestor.in/reports/fund-managers-bold-active-calls-matter/), 31 July 2025
- Tickertape, [How to use the Mutual Fund Screener](https://www.tickertape.in/blog/how-to-use-tickertape-mutual-fund-screener/)
- Overlap tools: [AdvisorKhoj](https://advisorkhoj.com/mutual-funds-research/mutual-fund-portfolio-overlap), [Dezerv](https://www.dezerv.in/mutual-funds/portfolio-overlap/), [sharpely](https://sharpely.in/mutual-funds/overlap-calculator)
- AMFI, [Portfolio disclosure directory](https://www.amfiindia.com/online-center/portfolio-disclosure)
- SEBI, [FAQ on research analysts, July 2025](https://www.sebi.gov.in/sebi_data/faqfiles/jul-2025/1753269723942.pdf)
- NSE Indices, [Disclaimer](https://niftyindices.com/disclaimer)
