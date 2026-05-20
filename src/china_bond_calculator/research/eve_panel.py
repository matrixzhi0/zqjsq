from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from ..curve import CurveNode, ZeroCurve
from ..conventions import PBOC_YTM
from ..data import DatabaseConfig
from ..pricer import ChinaBondPricer
from .calculator_adapter import build_code_reference_dates
from .curve_repository import WindCurveRepository
from .fair_value_panel import build_bucket_rules
from .strategy_returns import (
    load_fair_value_candidates,
    load_terms_map,
    parse_tenor_label,
    select_candidates,
)


@dataclass(frozen=True)
class FixedEVERecord:
    strategy_family: str
    issuer_bucket: str
    target_tenor_label: str
    horizon_label: str
    code: str
    bond_short_name: str | None
    issuer_name: str | None
    basic_info_source: str
    start_date: date
    benchmark_source: str
    benchmark_curve_date: date
    curve_date_lag_days: int
    remaining_term_years: float
    selection_term_gap_years: float
    observed_yield_pct: float
    benchmark_yield_pct: float
    valuation_spread_bp: float
    base_dirty_price: float
    curve_anchor_yield_pct: float
    dv01_curve: float
    curve_duration: float
    eve_parallel_up: float
    eve_parallel_down: float
    eve_front_end_up: float
    eve_front_end_down: float
    eve_steepener: float
    eve_flattener: float
    eve_cost: float
    krd_values: tuple[tuple[str, float], ...]

    def to_row(self) -> dict[str, Any]:
        row = {
            "strategy_family": self.strategy_family,
            "issuer_bucket": self.issuer_bucket,
            "target_tenor_label": self.target_tenor_label,
            "horizon_label": self.horizon_label,
            "code": self.code,
            "bond_short_name": self.bond_short_name,
            "issuer_name": self.issuer_name,
            "basic_info_source": self.basic_info_source,
            "start_date": self.start_date.isoformat(),
            "benchmark_source": self.benchmark_source,
            "benchmark_curve_date": self.benchmark_curve_date.isoformat(),
            "curve_date_lag_days": self.curve_date_lag_days,
            "remaining_term_years": round(self.remaining_term_years, 8),
            "selection_term_gap_years": round(self.selection_term_gap_years, 8),
            "observed_yield_pct": round(self.observed_yield_pct, 8),
            "benchmark_yield_pct": round(self.benchmark_yield_pct, 8),
            "valuation_spread_bp": round(self.valuation_spread_bp, 8),
            "base_dirty_price": round(self.base_dirty_price, 8),
            "curve_anchor_yield_pct": round(self.curve_anchor_yield_pct, 8),
            "dv01_curve": round(self.dv01_curve, 8),
            "curve_duration": round(self.curve_duration, 8),
            "eve_parallel_up": round(self.eve_parallel_up, 8),
            "eve_parallel_down": round(self.eve_parallel_down, 8),
            "eve_front_end_up": round(self.eve_front_end_up, 8),
            "eve_front_end_down": round(self.eve_front_end_down, 8),
            "eve_steepener": round(self.eve_steepener, 8),
            "eve_flattener": round(self.eve_flattener, 8),
            "eve_cost": round(self.eve_cost, 8),
        }
        for tenor_label, value in self.krd_values:
            row[f"krd_{tenor_label.lower()}"] = round(value, 8)
        return row


def build_fixed_eve_panel(
    *,
    config: DatabaseConfig,
    fair_value_csv: str | Any,
    universe_config: dict[str, Any],
    horizons: list[str],
    roll_tenors: list[str],
    long_tenors: list[str],
    shock_config: dict[str, Any],
) -> list[FixedEVERecord]:
    candidates = load_fair_value_candidates(fair_value_csv)
    selections = select_candidates(candidates=candidates, roll_tenors=roll_tenors, long_tenors=long_tenors)
    if not selections:
        return []

    rules = {rule.name: rule for rule in build_bucket_rules(universe_config)}
    sources = sorted({rules[selection.issuer_bucket].benchmark_source for selection in selections if selection.issuer_bucket in rules})
    curve_store = WindCurveRepository(config).load_curve_store(
        sources=sources,
        start_date=min(selection.trade_date for selection in selections),
        end_date=max(selection.trade_date for selection in selections),
    )
    reference_dates = build_code_reference_dates((selection.code, selection.trade_date) for selection in selections)
    terms_map = load_terms_map(
        config=config,
        codes=sorted({selection.code for selection in selections}),
        reference_dates=reference_dates,
    )
    pricer = ChinaBondPricer()

    parallel = dict(shock_config.get("parallel", {}))
    front_end = dict(shock_config.get("front_end", {}))
    curve_shape = dict(shock_config.get("curve_shape", {}))
    krd_config = dict(shock_config.get("krd", {}))
    krd_labels = [str(item) for item in krd_config.get("key_tenors", ["3M", "6M", "1Y", "2Y", "3Y", "5Y", "7Y", "10Y"])]
    krd_bump_bp = float(krd_config.get("bump_bp", 1.0))

    records: list[FixedEVERecord] = []
    for selection in selections:
        terms = terms_map.get(selection.code)
        rule = rules.get(selection.issuer_bucket)
        if terms is None or rule is None:
            continue

        snapshot = curve_store.resolve_snapshot(rule.benchmark_source, selection.trade_date)
        if snapshot is None:
            continue

        base_curve = snapshot.to_zero_curve().with_valuation_spread(
            (selection.observed_yield_pct - selection.benchmark_yield_pct) / 100.0
        )
        try:
            base_dirty_price = dirty_price_from_curve(
                pricer=pricer,
                terms=terms,
                settlement_date=selection.trade_date,
                curve=base_curve,
            )
            shocked_values = compute_shocked_eve_values(
                pricer=pricer,
                terms=terms,
                settlement_date=selection.trade_date,
                base_curve=base_curve,
                base_dirty_price=base_dirty_price,
                parallel_up_bp=float(parallel.get("up_bp", 225.0)),
                parallel_down_bp=float(parallel.get("down_bp", -225.0)),
                front_end_up_bp=float(front_end.get("up_bp", 225.0)),
                front_end_down_bp=float(front_end.get("down_bp", -225.0)),
                front_end_full_tenor_years=float(front_end.get("full_tenor_years", 2.0)),
                front_end_fade_end_years=float(front_end.get("fade_end_years", 5.0)),
                steepener_bp=float(curve_shape.get("steepener_bp", 225.0)),
                flattener_bp=float(curve_shape.get("flattener_bp", -225.0)),
                twist_short_end_years=float(curve_shape.get("short_end_years", 2.0)),
                twist_long_end_years=float(curve_shape.get("long_end_years", 10.0)),
            )
            krd_values = compute_key_rate_durations(
                pricer=pricer,
                terms=terms,
                settlement_date=selection.trade_date,
                base_curve=base_curve,
                base_dirty_price=base_dirty_price,
                key_tenor_labels=krd_labels,
                bump_bp=krd_bump_bp,
            )
        except (RuntimeError, ValueError):
            continue

        for horizon_label in horizons:
            records.append(
                FixedEVERecord(
                    strategy_family=selection.strategy_family,
                    issuer_bucket=selection.issuer_bucket,
                    target_tenor_label=selection.target_tenor_label,
                    horizon_label=horizon_label,
                    code=selection.code,
                    bond_short_name=selection.bond_short_name,
                    issuer_name=selection.issuer_name,
                    basic_info_source=selection.basic_info_source,
                    start_date=selection.trade_date,
                    benchmark_source=rule.benchmark_source,
                    benchmark_curve_date=snapshot.curve_date,
                    curve_date_lag_days=(selection.trade_date - snapshot.curve_date).days,
                    remaining_term_years=selection.remaining_term_years,
                    selection_term_gap_years=selection.selection_term_gap_years,
                    observed_yield_pct=selection.observed_yield_pct,
                    benchmark_yield_pct=selection.benchmark_yield_pct,
                    valuation_spread_bp=(selection.observed_yield_pct - selection.benchmark_yield_pct) * 100.0,
                    base_dirty_price=base_dirty_price,
                    curve_anchor_yield_pct=selection.observed_yield_pct,
                    dv01_curve=shocked_values["dv01_curve"],
                    curve_duration=shocked_values["curve_duration"],
                    eve_parallel_up=shocked_values["eve_parallel_up"],
                    eve_parallel_down=shocked_values["eve_parallel_down"],
                    eve_front_end_up=shocked_values["eve_front_end_up"],
                    eve_front_end_down=shocked_values["eve_front_end_down"],
                    eve_steepener=shocked_values["eve_steepener"],
                    eve_flattener=shocked_values["eve_flattener"],
                    eve_cost=shocked_values["eve_cost"],
                    krd_values=tuple(krd_values.items()),
                )
            )
    return records


def compute_shocked_eve_values(
    *,
    pricer: ChinaBondPricer,
    terms: Any,
    settlement_date: date,
    base_curve: ZeroCurve,
    base_dirty_price: float,
    parallel_up_bp: float,
    parallel_down_bp: float,
    front_end_up_bp: float,
    front_end_down_bp: float,
    front_end_full_tenor_years: float,
    front_end_fade_end_years: float,
    steepener_bp: float,
    flattener_bp: float,
    twist_short_end_years: float,
    twist_long_end_years: float,
) -> dict[str, float]:
    eve_parallel_up = price_delta_for_curve(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=base_curve,
        base_dirty_price=base_dirty_price,
        node_shift_fn=lambda tenor_years: bp_to_decimal(parallel_up_bp),
    )
    eve_parallel_down = price_delta_for_curve(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=base_curve,
        base_dirty_price=base_dirty_price,
        node_shift_fn=lambda tenor_years: bp_to_decimal(parallel_down_bp),
    )
    eve_front_end_up = price_delta_for_curve(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=base_curve,
        base_dirty_price=base_dirty_price,
        node_shift_fn=lambda tenor_years: bp_to_decimal(front_end_up_bp)
        * front_end_weight(
            tenor_years,
            full_tenor_years=front_end_full_tenor_years,
            fade_end_years=front_end_fade_end_years,
        ),
    )
    eve_front_end_down = price_delta_for_curve(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=base_curve,
        base_dirty_price=base_dirty_price,
        node_shift_fn=lambda tenor_years: bp_to_decimal(front_end_down_bp)
        * front_end_weight(
            tenor_years,
            full_tenor_years=front_end_full_tenor_years,
            fade_end_years=front_end_fade_end_years,
        ),
    )
    eve_steepener = price_delta_for_curve(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=base_curve,
        base_dirty_price=base_dirty_price,
        node_shift_fn=lambda tenor_years: bp_to_decimal(steepener_bp)
        * twist_weight(
            tenor_years,
            short_end_years=twist_short_end_years,
            long_end_years=twist_long_end_years,
        ),
    )
    eve_flattener = price_delta_for_curve(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=base_curve,
        base_dirty_price=base_dirty_price,
        node_shift_fn=lambda tenor_years: bp_to_decimal(flattener_bp)
        * twist_weight(
            tenor_years,
            short_end_years=twist_short_end_years,
            long_end_years=twist_long_end_years,
        ),
    )

    parallel_up_1bp = price_delta_for_curve(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=base_curve,
        base_dirty_price=base_dirty_price,
        node_shift_fn=lambda tenor_years: bp_to_decimal(1.0),
    )
    parallel_down_1bp = price_delta_for_curve(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=base_curve,
        base_dirty_price=base_dirty_price,
        node_shift_fn=lambda tenor_years: bp_to_decimal(-1.0),
    )
    dv01_curve = -(parallel_up_1bp - parallel_down_1bp) / 2.0
    curve_duration = dv01_curve * 10000.0 / base_dirty_price if base_dirty_price else 0.0
    eve_cost = max(
        abs(eve_parallel_up),
        abs(eve_parallel_down),
        abs(eve_front_end_up),
        abs(eve_front_end_down),
        abs(eve_steepener),
        abs(eve_flattener),
    )
    return {
        "dv01_curve": dv01_curve,
        "curve_duration": curve_duration,
        "eve_parallel_up": eve_parallel_up,
        "eve_parallel_down": eve_parallel_down,
        "eve_front_end_up": eve_front_end_up,
        "eve_front_end_down": eve_front_end_down,
        "eve_steepener": eve_steepener,
        "eve_flattener": eve_flattener,
        "eve_cost": eve_cost,
    }


def compute_key_rate_durations(
    *,
    pricer: ChinaBondPricer,
    terms: Any,
    settlement_date: date,
    base_curve: ZeroCurve,
    base_dirty_price: float,
    key_tenor_labels: list[str],
    bump_bp: float,
) -> dict[str, float]:
    key_tenor_years = [parse_tenor_label(label) for label in key_tenor_labels]
    values: dict[str, float] = {}
    if base_dirty_price == 0.0:
        return {label: 0.0 for label in key_tenor_labels}
    for label, key_tenor in zip(key_tenor_labels, key_tenor_years, strict=True):
        shocked_curve = shift_curve_nodes(
            base_curve,
            node_shift_fn=lambda tenor_years, current_key=key_tenor: bp_to_decimal(bump_bp)
            * key_rate_weight(tenor_years, current_key=current_key, key_tenors=key_tenor_years),
        )
        shocked_price = dirty_price_from_curve(
            pricer=pricer,
            terms=terms,
            settlement_date=settlement_date,
            curve=shocked_curve,
        )
        values[label] = -(shocked_price - base_dirty_price) / (base_dirty_price * bp_to_decimal(bump_bp))
    return values


def price_delta_for_curve(
    *,
    pricer: ChinaBondPricer,
    terms: Any,
    settlement_date: date,
    base_curve: ZeroCurve,
    base_dirty_price: float | None = None,
    node_shift_fn,
) -> float:
    base_price = (
        base_dirty_price
        if base_dirty_price is not None
        else dirty_price_from_curve(
            pricer=pricer,
            terms=terms,
            settlement_date=settlement_date,
            curve=base_curve,
        )
    )
    shocked_curve = shift_curve_nodes(base_curve, node_shift_fn=node_shift_fn)
    shocked_price = dirty_price_from_curve(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        curve=shocked_curve,
    )
    return shocked_price - base_price


def dirty_price_from_curve(
    *,
    pricer: ChinaBondPricer,
    terms: Any,
    settlement_date: date,
    curve: ZeroCurve,
) -> float:
    dirty_price = 0.0
    for cashflow in pricer._remaining_cashflows(terms, settlement_date):  # noqa: SLF001 - reused for fast scenario PV
        tenor_years = pricer._year_fraction(settlement_date, cashflow.payment_date, PBOC_YTM.day_count)  # noqa: SLF001
        dirty_price += cashflow.amount * curve.discount_factor(tenor_years)
    return dirty_price


def shift_curve_nodes(base_curve: ZeroCurve, *, node_shift_fn) -> ZeroCurve:
    nodes = [
        CurveNode(tenor_years=node.tenor_years, zero_rate=node.zero_rate + node_shift_fn(node.tenor_years))
        for node in base_curve.nodes
    ]
    return ZeroCurve(
        nodes=nodes,
        interpolation=base_curve.interpolation,
        compounding=base_curve.compounding,
        spread_curve=base_curve.spread_curve,
        valuation_spread=base_curve.valuation_spread,
    )


def front_end_weight(
    tenor_years: float,
    *,
    full_tenor_years: float,
    fade_end_years: float,
) -> float:
    if tenor_years <= full_tenor_years:
        return 1.0
    if tenor_years >= fade_end_years:
        return 0.0
    return (fade_end_years - tenor_years) / (fade_end_years - full_tenor_years)


def twist_weight(
    tenor_years: float,
    *,
    short_end_years: float,
    long_end_years: float,
) -> float:
    if tenor_years <= short_end_years:
        return 1.0
    if tenor_years >= long_end_years:
        return -1.0
    return 1.0 - 2.0 * ((tenor_years - short_end_years) / (long_end_years - short_end_years))


def key_rate_weight(
    tenor_years: float,
    *,
    current_key: float,
    key_tenors: list[float],
) -> float:
    ordered = sorted(key_tenors)
    index = ordered.index(current_key)
    if index == 0:
        next_key = ordered[index + 1]
        if tenor_years <= current_key:
            return 1.0
        if tenor_years >= next_key:
            return 0.0
        return (next_key - tenor_years) / (next_key - current_key)
    if index == len(ordered) - 1:
        previous_key = ordered[index - 1]
        if tenor_years <= previous_key:
            return 0.0
        if tenor_years >= current_key:
            return 1.0
        return (tenor_years - previous_key) / (current_key - previous_key)

    previous_key = ordered[index - 1]
    next_key = ordered[index + 1]
    if tenor_years <= previous_key or tenor_years >= next_key:
        return 0.0
    if tenor_years == current_key:
        return 1.0
    if tenor_years < current_key:
        return (tenor_years - previous_key) / (current_key - previous_key)
    return (next_key - tenor_years) / (next_key - current_key)


def bp_to_decimal(value_bp: float) -> float:
    return value_bp / 10000.0


def summarize_eve_panel(records: list[FixedEVERecord]) -> dict[str, Any]:
    bucket_counts: dict[str, int] = {}
    strategy_counts: dict[str, int] = {}
    for record in records:
        bucket_counts[record.issuer_bucket] = bucket_counts.get(record.issuer_bucket, 0) + 1
        strategy_counts[record.strategy_family] = strategy_counts.get(record.strategy_family, 0) + 1
    return {
        "row_count": len(records),
        "bucket_counts": bucket_counts,
        "strategy_counts": strategy_counts,
        "min_start_date": min((record.start_date for record in records), default=None),
        "max_start_date": max((record.start_date for record in records), default=None),
        "max_eve_cost": max((record.eve_cost for record in records), default=0.0),
    }
