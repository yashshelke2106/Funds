-- The ISIN security-type rule (D-031) applies to Indian ISINs only: a foreign ISIN can't be 'non-ordinary'.
SELECT 't08_foreign_marked_non_ordinary' AS test, fund_id || ' ' || month || ' ' || sec_key AS detail
FROM intermediate.fund_exposure
WHERE non_ordinary AND foreign_isin
UNION ALL
-- It applies to both sides: the index fund's preference share is flagged where the fund does not hold it (D-107).
SELECT 't08_non_ordinary_not_flagged', fund_id || ' ' || month || ' ' || sec_key
FROM marts.fund_month_weights
WHERE sec_key LIKE 'IN%' AND substr(sec_key, 8, 2) <> '01' AND NOT non_ordinary;
