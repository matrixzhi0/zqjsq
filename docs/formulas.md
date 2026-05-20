# Formulas

## Fixed-Rate Fair-Value Proxy

Phase 1 fair value is defined as a benchmark-yield proxy.

For bond `i` on date `t`:

```text
y_obs(i, t) = observed CNBD yield from ciop
y_bmk(i, t) = linearly interpolated benchmark curve yield at remaining tenor
spread_bp(i, t) = 100 * (y_obs(i, t) - y_bmk(i, t))
```

Where:

- `y_obs` is in percent
- `y_bmk` is in percent
- `spread_bp` is in basis points

## Interpolation Rule

Given benchmark nodes `(x0, y0)` and `(x1, y1)` around target tenor `x`:

```text
w = (x - x0) / (x1 - x0)
y(x) = y0 + w * (y1 - y0)
```

If `x` is outside the node range, the phase-1 implementation clamps to the nearest endpoint and flags `tenor_clamped = true`.

## Local-Government Proxy Rule

Until a dedicated local-government benchmark curve is loaded:

```text
benchmark_source(local_gov) = WindEDB_TB_ytm
```

This creates a Treasury-relative spread measure for local-government bonds. It should not be interpreted as a true local-government OAS.

## Fixed-Only EVE Panel

Phase 1 EVE uses the benchmark curve plus the observed bond-vs-benchmark valuation spread:

```text
spread(i, t) = y_obs(i, t) - y_bmk(i, t)
curve_base(i, t) = benchmark_zero_curve(t) + spread(i, t)
EVE(i, t, s) = PV(curve_base(i, t) + shock_s) - PV(curve_base(i, t))
```

The current fixed-only shock set is:

- parallel up/down: `+225bp` and `-225bp` at all nodes
- front-end up/down: `+225bp` and `-225bp` up to `2Y`, fading linearly to `0bp` by `5Y`
- steepener/flattener: a linear twist from `+225bp` at `2Y` to `-225bp` at `10Y`, with the opposite sign for flattener

`eve_cost` is defined as:

```text
eve_cost(i, t) = max(
  |EVE_parallel_up|,
  |EVE_parallel_down|,
  |EVE_front_end_up|,
  |EVE_front_end_down|,
  |EVE_steepener|,
  |EVE_flattener|
)
```

## Key-Rate Duration Approximation

Key-rate duration is computed with a `1bp` localized bump at standard key tenors:

```text
K = {3M, 6M, 1Y, 2Y, 3Y, 5Y, 7Y, 10Y}
KRD_k = - (P_k_up - P_base) / (P_base * 1bp)
```

The node bump uses a triangular weight around each key tenor so the bump is localized instead of fully parallel.
