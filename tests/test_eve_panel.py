from __future__ import annotations

from datetime import date

from china_bond_calculator.curve import CurveNode, ZeroCurve
from china_bond_calculator.models import BondTerms
from china_bond_calculator.pricer import ChinaBondPricer
from china_bond_calculator.research.eve_panel import (
    compute_key_rate_durations,
    compute_shocked_eve_values,
    front_end_weight,
    key_rate_weight,
    twist_weight,
)


def build_sample_terms() -> BondTerms:
    return BondTerms(
        code="TEST.IB",
        issue_date=date(2024, 1, 1),
        maturity_date=date(2029, 1, 1),
        coupon_rate=0.02,
        coupon_frequency=1,
        settlement_lag=1,
    )


def build_sample_curve() -> ZeroCurve:
    return ZeroCurve(
        nodes=[
            CurveNode(0.25, 0.015),
            CurveNode(0.5, 0.0155),
            CurveNode(1.0, 0.016),
            CurveNode(2.0, 0.017),
            CurveNode(3.0, 0.018),
            CurveNode(5.0, 0.02),
            CurveNode(7.0, 0.021),
            CurveNode(10.0, 0.022),
        ]
    )


def test_front_end_weight_tapers_to_zero() -> None:
    assert front_end_weight(1.0, full_tenor_years=2.0, fade_end_years=5.0) == 1.0
    assert front_end_weight(5.0, full_tenor_years=2.0, fade_end_years=5.0) == 0.0
    assert 0.0 < front_end_weight(3.0, full_tenor_years=2.0, fade_end_years=5.0) < 1.0


def test_twist_weight_changes_sign_across_curve() -> None:
    assert twist_weight(1.0, short_end_years=2.0, long_end_years=10.0) == 1.0
    assert twist_weight(10.0, short_end_years=2.0, long_end_years=10.0) == -1.0
    assert twist_weight(6.0, short_end_years=2.0, long_end_years=10.0) == 0.0


def test_key_rate_weight_is_localized() -> None:
    key_tenors = [0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0]
    assert key_rate_weight(2.0, current_key=2.0, key_tenors=key_tenors) == 1.0
    assert key_rate_weight(5.0, current_key=2.0, key_tenors=key_tenors) == 0.0
    assert 0.0 < key_rate_weight(2.5, current_key=2.0, key_tenors=key_tenors) < 1.0


def test_eve_shock_monotonicity_for_fixed_bond() -> None:
    pricer = ChinaBondPricer()
    terms = build_sample_terms()
    curve = build_sample_curve()
    settlement_date = date(2026, 1, 1)
    base_dirty_price = pricer.price_from_curve(terms=terms, settlement_date=settlement_date, curve=curve).dirty_price

    shock_100 = compute_shocked_eve_values(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=curve,
        base_dirty_price=base_dirty_price,
        parallel_up_bp=100.0,
        parallel_down_bp=-100.0,
        front_end_up_bp=100.0,
        front_end_down_bp=-100.0,
        front_end_full_tenor_years=2.0,
        front_end_fade_end_years=5.0,
        steepener_bp=100.0,
        flattener_bp=-100.0,
        twist_short_end_years=2.0,
        twist_long_end_years=10.0,
    )
    shock_225 = compute_shocked_eve_values(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=curve,
        base_dirty_price=base_dirty_price,
        parallel_up_bp=225.0,
        parallel_down_bp=-225.0,
        front_end_up_bp=225.0,
        front_end_down_bp=-225.0,
        front_end_full_tenor_years=2.0,
        front_end_fade_end_years=5.0,
        steepener_bp=225.0,
        flattener_bp=-225.0,
        twist_short_end_years=2.0,
        twist_long_end_years=10.0,
    )

    assert shock_100["eve_parallel_up"] < 0.0
    assert abs(shock_225["eve_parallel_up"]) > abs(shock_100["eve_parallel_up"])


def test_key_rate_durations_are_positive_for_bullet_bond() -> None:
    pricer = ChinaBondPricer()
    terms = build_sample_terms()
    curve = build_sample_curve()
    settlement_date = date(2026, 1, 1)
    base_dirty_price = pricer.price_from_curve(terms=terms, settlement_date=settlement_date, curve=curve).dirty_price

    krd = compute_key_rate_durations(
        pricer=pricer,
        terms=terms,
        settlement_date=settlement_date,
        base_curve=curve,
        base_dirty_price=base_dirty_price,
        key_tenor_labels=["1Y", "2Y", "3Y", "5Y", "7Y", "10Y"],
        bump_bp=1.0,
    )

    assert krd["1Y"] >= 0.0
    assert krd["2Y"] >= 0.0
    assert sum(krd.values()) > 0.0
