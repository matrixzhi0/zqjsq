# AGENTS.md

## Project Goal
Build a reproducible research and backtest framework comparing:
- rolling short fixed-rate bonds
- long fixed-rate bonds
- long floating-rate notes
- long fixed-rate bonds + pay-fixed IRS overlay

The comparison must be done on:
- holding-period return / excess return
- EVE usage
- liquidity / FTP / margin cost
- resource-adjusted score

## Working Rules
- Do not rewrite existing data connectors unless strictly necessary.
- Reuse existing bond calculator through adapters and wrappers.
- All pricing outputs must be reproducible from config files.
- Separate raw data, derived data, models, backtests, and reports.
- Every formula must be documented in code comments and docs/formulas.md.
- Every new module must include tests.
- Do not optimize prematurely; build the MVP first.
- Unless explicitly requested, do not introduce ATSM into phase 1 MVP.
- Unless explicitly requested, do not spawn subagents.

## Current MVP Scope
- Curves loaded from Wind into SQL:
  - Treasury YTM curve
  - CDB YTM curve
  - Treasury active curve
  - CDB active curve
  - FR007 fixing and spot curve
- Fixed-rate fair-value research starts with:
  - treasury
  - local-government bonds
  - CDB bonds
- Local-government fair-value uses Treasury curve as a benchmark proxy until a dedicated local-government curve is loaded.
- FRN and IRS overlay remain phase-2 work until terms and swap curves are fully connected.

## Required Deliverables
- daily fixed-bond fair-value panel
- daily strategy panel for 4 strategy families
- daily EVE shock panel
- daily liquidity cost panel
- score panel and breakeven rolling tenor solver
- one research notebook and one CLI entrypoint

## Coding Rules
- Prefer small pure functions.
- Use typed Python.
- Use pandas only if it materially simplifies the implementation.
- Add regression tests for pricing identities and curve interpolation.
