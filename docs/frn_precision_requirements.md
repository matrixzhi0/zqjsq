# FRN Precision Requirements

## Current data already available

- `ibh_fct_bond_daily_features.rate_type`
  - identifies floating-rate bonds in the research universe
- `wind_frn_terms`
  - `base_rate`
  - `spread_pct`
  - `coupon_rate_pct`
  - `base_rate_level_pct`
  - `spread_level_pct`
  - `interest_floor_pct`
  - `issue_first_price_date`
- `wind_frn_cashflow`
  - realized coupon and principal cashflows through maturity
- `cfets_daily`
  - clean price and full price, so accrued interest can be reconstructed
- `wind_time_series_values`
  - `WindEDB_FR007`
  - `WindEDB_TB_ytm`
  - `WindEDB_CDB_ytm`

## Still missing for forward-consistent FRN pricing

- `reset_frequency`
  - e.g. quarterly vs annual reset
- `reset_tenor`
  - e.g. `3M FR007`, `1Y LPR`
- `last_reset_date`
  - needed to anchor the current coupon period
- `next_reset_date`
  - needed to separate fixed-known and forward-projected coupons
- `fixing_lag_days`
  - same-day, lagged, or lookback fixing
- `day_count`
  - coupon accrual basis for projected cashflows
- `business_day_adjustment`
  - following / modified following / unadjusted
- `calendar`
  - interbank holiday handling
- `averaging_rule`
  - fixing, simple average, compounding, or other benchmark observation rule

## Still missing for IRS overlay precision

- fixed-leg pay frequency
- fixed-leg day count
- floating-leg reset tenor and fixing lag
- discounting vs forwarding curve convention
- basis shock definition
- initial margin / variation margin liquidity assumptions
- fees and clearing cost assumptions

## Practical implication

- Current `long_frn` and `fixed_plus_irs` outputs are directionally useful.
- They are not yet strict no-arbitrage fair-value outputs.
- The next precision upgrade should focus on reset rules first, then IRS conventions, then liquidity and margin costs.
