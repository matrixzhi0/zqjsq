# Research Design

## Objective

Build a reproducible fixed-income research workflow on top of the existing bond calculator and SQL-backed data loaders.

Phase 1 starts from the data and curve inputs that already exist in the repository:

- Treasury YTM curve
- CDB YTM curve
- Treasury active curve
- CDB active curve
- FR007 fixing and spot curve
- Daily bond features from `ibh_fct_bond_daily_features`
- Daily valuation snapshots from `ciop`
- Primary issue terms from `wind_bond_issue_primary`
- Explicit local-government cashflows from `wind_local_gov_bond_cashflow`

Static bond terms are sourced in this order:

1. `local_gov_bond_basic_info` when an exact code match exists
2. `wind_bond_issue_primary` when an exact code match exists
3. `ibh_fct_bond_daily_features` as the final fallback

Despite the table name, `local_gov_bond_basic_info` currently contains Treasury, CDB, and local-government bonds in this environment, so it is treated as the first static-info source when a code matches exactly.

## Current MVP Scope

Current implementation scope is fixed-rate fair-value research for:

- Treasury
- Local-government bonds
- CDB bonds

Current exclusions:

- FRN pricing layer
- IRS overlay
- ATSM term premium
- Dedicated local-government benchmark curve

Until a local-government curve is loaded, local-government bonds use the Treasury YTM curve as a benchmark proxy. This is an explicit temporary assumption and should be treated as a proxy spread framework, not a full OAS framework.

## Time Horizon

- Research start date: `2010-01-01`
- Current curve coverage:
  - Treasury and CDB curve observations start on `2010-01-04`
  - FR007 observations start on `2012-05-21`
- Current bond sample coverage should be discovered from SQL at runtime and reported by each panel builder

## Asset Buckets

- `treasury`: `bond_type_cfets == 国债`
- `local_gov`: `bond_type_cfets == 地方政府债`
- `cdb`: bonds identified as CDB within the broader `金融债` population

## Phase-1 Deliverables

1. Data contracts for bond and curve inputs
2. Curve repository adapter from SQL to `ZeroCurve`
3. Fixed-rate fair-value panel using interpolated benchmark yields
4. Reproducible CLI entrypoint and output files under `outputs/`
5. Fixed-only EVE panel for `roll_short` and `long_fixed`

## Phase-1 Fair-Value Definition

Phase 1 uses a benchmark-yield proxy rather than a true OAS engine.

Per bond-date observation:

1. classify the issuer bucket
2. map the bucket to a benchmark curve source
3. interpolate the benchmark yield at the bond's remaining term
4. compute the bond-vs-benchmark spread in bp

Fields produced by the MVP fair-value panel:

- `trade_date`
- `code`
- `bond_short_name`
- `issuer_bucket`
- `benchmark_source`
- `benchmark_curve_date`
- `remaining_term_years`
- `observed_yield_pct`
- `benchmark_yield_pct`
- `yield_spread_bp`
- `tenor_clamped`
- `uses_benchmark_proxy`

## Next Steps After MVP

Once the fixed proxy panel is stable, the next expansion steps are:

1. extend the current fixed-only strategy and EVE panels to FRN and IRS overlay
2. add FRN terms and forward-consistent FR007 pricing
3. add IRS and basis curves
4. upgrade benchmark-spread proxy to OAS / ASW*
