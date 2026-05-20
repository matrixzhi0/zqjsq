# China Bond Calculator

QuantLib-based China bond calculator with a China-specific conventions layer.

Detailed migration and schema notes:

- `docs/bond_calculator_migration_guide.md`
- `examples/README.md`

## Scope

- Fixed-rate bonds
- Zero-coupon bonds
- Clean / dirty price and YTM conversion
- Accrued interest
- Modified duration, DV01, convexity
- Portfolio aggregation and yield-shock scenarios
- MySQL sample loading from `ibh_fct_bond_daily_features`, `ciop`, and optional `wind_bond_issue_primary`

## Current design

- `PBOC_YTM`: bond yield / price conversion layer
- `CFETS_CNBD`: risk-output convention layer
- `ZeroCurve`: linear or monotone Hermite interpolation
- `BondDataRepository`: sample loaders and primary-issue candidate lookup
- `PortfolioPricer`: portfolio aggregation and scenario PnL

## Install

```bash
py -3.12 -m pip install -e .[dev]
```

## Database config

Preferred: create `config/db.toml` by copying `config/db.example.toml`.

```toml
[database]
host = "127.0.0.1"
user = "replace_me"
password = "replace_me"
database = "finance"
charset = "utf8mb4"
```

Env vars are still supported:

```bash
set BOND_DB_HOST=127.0.0.1
set BOND_DB_USER=replace_me
set BOND_DB_PASSWORD=replace_me
set BOND_DB_NAME=finance
```

PowerShell:

```powershell
$env:BOND_DB_HOST="127.0.0.1"
$env:BOND_DB_USER="replace_me"
$env:BOND_DB_PASSWORD="replace_me"
$env:BOND_DB_NAME="finance"
```

## Single-bond demo

```bash
py -3.12 -m china_bond_calculator.demo --db-config config/db.toml --code 809239.IB --trade-date 2025-06-30
```

## Portfolio demo

```bash
py -3.12 -m china_bond_calculator.demo --db-config config/db.toml --holdings 809239.IB:1000000,809236.IB:500000 --trade-date 2025-06-30 --parallel-shift-bp 10
```

## Position table + curve demo

Position CSV:

```csv
position_id,code,face_amount,valuation_spread_bp
P1,809239.IB,1000000,0
P2,809236.IB,500000,15
```

Curve CSV:

```csv
tenor_years,zero_rate
0.5,0.0150
1.0,0.0155
2.0,0.0165
3.0,0.0175
5.0,0.0185
7.0,0.0190
10.0,0.0195
```

Run:

```bash
py -3.12 -m china_bond_calculator.demo --db-config config/db.toml --positions-file examples/positions_curve.csv --curve-file examples/curve_base.csv --trade-date 2025-06-30
```

More reproducible demos and golden answers:

- `examples/demo_cases.json`
- `examples/golden/*.json`
- `py -3 scripts/generate_demo_answers.py --db-config config/db.toml --validate`

## Tests

Unit tests:

```bash
py -3.12 -m pytest
```

Live database tests:

```bash
set RUN_DB_TESTS=1
py -3.12 -m pytest -m integration
```

## Current limitations

- FRN, callable/puttable bonds, and amortizing bonds are not fully implemented yet
- If primary issue terms cannot be matched, maturity and coupon frequency fall back to inferred values
- Calendar adjustment is still simplified to unadjusted scheduling
