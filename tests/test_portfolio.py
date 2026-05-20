from datetime import date

from china_bond_calculator.conventions import CFETS_CNBD
from china_bond_calculator.curve import CurveNode, InterpolationMethod, ZeroCurve
from china_bond_calculator.models import BondPosition, BondTerms, RateType, YieldScenario
from china_bond_calculator.portfolio import PortfolioPricer


def make_terms(code: str, coupon_rate: float, maturity_date: date) -> BondTerms:
    return BondTerms(
        code=code,
        name=code,
        issue_date=date(2024, 1, 15),
        maturity_date=maturity_date,
        coupon_rate=coupon_rate,
        coupon_frequency=2,
        rate_type=RateType.FIXED,
    )


def test_portfolio_aggregates_position_values():
    pricer = PortfolioPricer()
    settlement_date = date(2025, 3, 21)
    positions = [
        BondPosition(terms=make_terms("BOND1.IB", 0.021, date(2027, 1, 15)), face_amount=1000.0, base_ytm=0.0195),
        BondPosition(terms=make_terms("BOND2.IB", 0.025, date(2028, 1, 15)), face_amount=2000.0, base_ytm=0.0220),
    ]

    result = pricer.price_positions_from_ytm(positions, settlement_date, CFETS_CNBD)

    assert len(result.positions) == 2
    assert abs(result.total_clean_value - sum(item.clean_value for item in result.positions)) < 1e-10
    assert abs(result.total_dirty_value - sum(item.dirty_value for item in result.positions)) < 1e-10
    assert abs(result.total_dv01 - sum(item.dv01_value for item in result.positions)) < 1e-10
    assert result.weighted_modified_duration > 0.0
    assert result.weighted_convexity > 0.0


def test_parallel_yield_scenario_generates_negative_pnl_for_long_bond_portfolio():
    pricer = PortfolioPricer()
    settlement_date = date(2025, 3, 21)
    positions = [
        BondPosition(terms=make_terms("BOND1.IB", 0.021, date(2027, 1, 15)), face_amount=1000.0, base_ytm=0.0195),
        BondPosition(terms=make_terms("BOND2.IB", 0.025, date(2030, 1, 15)), face_amount=2000.0, base_ytm=0.0220),
    ]

    scenario = YieldScenario(name="parallel_up_10bp", parallel_shift_bp=10.0)
    result = pricer.apply_yield_scenario(positions, settlement_date, scenario, CFETS_CNBD)

    assert result.shocked.total_dirty_value < result.base.total_dirty_value
    assert result.pnl_dirty_value < 0.0


def test_portfolio_can_be_priced_from_curve():
    pricer = PortfolioPricer()
    settlement_date = date(2025, 3, 21)
    positions = [
        BondPosition(terms=make_terms("BOND1.IB", 0.021, date(2027, 1, 15)), face_amount=1000.0, base_ytm=0.0195),
        BondPosition(terms=make_terms("BOND2.IB", 0.025, date(2028, 1, 15)), face_amount=2000.0, base_ytm=0.0220),
    ]
    curve = ZeroCurve(
        nodes=[
            CurveNode(0.5, 0.0160),
            CurveNode(1.0, 0.0165),
            CurveNode(2.0, 0.0175),
            CurveNode(3.0, 0.0180),
            CurveNode(5.0, 0.0190),
        ],
        interpolation=InterpolationMethod.HERMITE,
    )

    result = pricer.price_positions_from_curve(positions, settlement_date, curve, CFETS_CNBD)

    assert len(result.positions) == 2
    assert result.total_dirty_value > 0.0
    assert all(item.pricing.ytm > 0.0 for item in result.positions)
    assert abs(result.total_dv01 - sum(item.dv01_value for item in result.positions)) < 1e-10


def test_position_valuation_spread_affects_curve_price():
    pricer = PortfolioPricer()
    settlement_date = date(2025, 3, 21)
    curve = ZeroCurve(
        nodes=[
            CurveNode(0.5, 0.0160),
            CurveNode(1.0, 0.0165),
            CurveNode(2.0, 0.0175),
            CurveNode(3.0, 0.0180),
            CurveNode(5.0, 0.0190),
        ],
        interpolation=InterpolationMethod.HERMITE,
    )
    base_position = BondPosition(
        terms=make_terms("BOND1.IB", 0.021, date(2027, 1, 15)),
        face_amount=1000.0,
        base_ytm=0.0195,
    )
    spread_position = BondPosition(
        terms=make_terms("BOND1.IB", 0.021, date(2027, 1, 15)),
        face_amount=1000.0,
        base_ytm=0.0195,
        metadata={"valuation_spread_bp": 25.0},
    )

    base_result = pricer.price_positions_from_curve([base_position], settlement_date, curve, CFETS_CNBD)
    spread_result = pricer.price_positions_from_curve([spread_position], settlement_date, curve, CFETS_CNBD)

    assert spread_result.total_dirty_value < base_result.total_dirty_value
    assert spread_result.positions[0].pricing.ytm > base_result.positions[0].pricing.ytm
