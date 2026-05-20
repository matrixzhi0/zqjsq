from datetime import date

from china_bond_calculator.conventions import CFETS_CNBD, PBOC_YTM
from china_bond_calculator.curve import CurveNode, InterpolationMethod, ZeroCurve
from china_bond_calculator.models import BondTerms, ExplicitCashflow, PaymentDateMode, RateType
from china_bond_calculator.pricer import ChinaBondPricer


def make_terms() -> BondTerms:
    return BondTerms(
        code="UNITTEST.IB",
        name="Synthetic 3Y",
        issue_date=date(2024, 1, 15),
        maturity_date=date(2027, 1, 15),
        coupon_rate=0.021,
        coupon_frequency=2,
        rate_type=RateType.FIXED,
    )


def test_price_and_ytm_are_invertible():
    pricer = ChinaBondPricer()
    terms = make_terms()
    settlement_date = date(2025, 3, 21)
    ytm = 0.0195
    pricing = pricer.price_from_ytm(terms, ytm, settlement_date, PBOC_YTM)
    solved_ytm = pricer.ytm_from_clean_price(terms, pricing.clean_price, settlement_date, PBOC_YTM)
    assert abs(solved_ytm - ytm) < 1e-10


def test_risk_metrics_are_positive_and_consistent():
    pricer = ChinaBondPricer()
    terms = make_terms()
    settlement_date = date(2025, 3, 21)
    ytm = 0.0195
    pricing = pricer.price_from_ytm(terms, ytm, settlement_date, CFETS_CNBD)
    bump = CFETS_CNBD.risk_bump_bp / 10000.0
    dirty_up = pricer.price_from_ytm(terms, ytm + bump, settlement_date, CFETS_CNBD).dirty_price
    dirty_down = pricer.price_from_ytm(terms, ytm - bump, settlement_date, CFETS_CNBD).dirty_price
    expected_dv01 = -(dirty_up - dirty_down) / (2.0 * CFETS_CNBD.risk_bump_bp)
    assert pricing.dirty_price > pricing.clean_price
    assert pricing.modified_duration > 0.0
    assert pricing.dv01 > 0.0
    assert pricing.convexity > 0.0
    assert abs(pricing.dv01 - pricing.modified_duration * pricing.dirty_price / 10000.0) < 1e-10
    assert abs(pricing.dv01 - expected_dv01) < 1e-10


def test_curve_pricing_runs_with_hermite_curve():
    pricer = ChinaBondPricer()
    terms = make_terms()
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
    pricing = pricer.price_from_curve(terms, settlement_date, curve, CFETS_CNBD)
    assert pricing.clean_price > 0.0
    assert pricing.ytm > 0.0


def test_zero_coupon_clean_price_subtracts_discount_accrual():
    pricer = ChinaBondPricer()
    terms = BondTerms(
        code="TBILL.IB",
        name="Synthetic T-Bill",
        issue_date=date(2024, 12, 12),
        maturity_date=date(2025, 6, 12),
        coupon_rate=0.012198,
        coupon_frequency=0,
        rate_type=RateType.ZERO,
    )
    settlement_date = date(2025, 5, 23)
    pricing = pricer.price_from_ytm(terms, 0.014096, settlement_date, CFETS_CNBD)

    expected_dirty = 100.0 / (1.0 + 0.014096 * 20.0 / 365.0)
    expected_accrued = 100.0 * 0.012198 * 161.0 / 365.0

    assert abs(pricing.dirty_price - expected_dirty) < 1e-10
    assert abs(pricing.accrued_interest - expected_accrued) < 1e-10
    assert abs(pricing.clean_price - (expected_dirty - expected_accrued)) < 1e-10


def test_payment_date_override_affects_discount_but_not_accrual():
    pricer = ChinaBondPricer()
    contract_terms = BondTerms(
        code="230003.IB",
        name="23附息国债03",
        issue_date=date(2023, 2, 15),
        maturity_date=date(2026, 2, 15),
        coupon_rate=0.0246,
        coupon_frequency=1,
        rate_type=RateType.FIXED,
        payment_date_mode=PaymentDateMode.CONTRACT,
    )
    realized_terms = BondTerms(
        code="230003.IB",
        name="23附息国债03",
        issue_date=date(2023, 2, 15),
        maturity_date=date(2026, 2, 15),
        coupon_rate=0.0246,
        coupon_frequency=1,
        rate_type=RateType.FIXED,
        payment_date_mode=PaymentDateMode.REALIZED,
        payment_date_overrides={date(2026, 2, 15): date(2026, 2, 24)},
    )

    settlement_date = date(2025, 5, 24)
    ytm = 0.014169
    contract_pricing = pricer.price_from_ytm(contract_terms, ytm, settlement_date, CFETS_CNBD)
    realized_pricing = pricer.price_from_ytm(realized_terms, ytm, settlement_date, CFETS_CNBD)

    expected_dirty = 102.46 / ((1.0 + ytm) ** (276.0 / 365.0))
    expected_accrued = 2.46 * (98.0 / 365.0)

    assert abs(realized_pricing.accrued_interest - contract_pricing.accrued_interest) < 1e-10
    assert realized_pricing.clean_price < contract_pricing.clean_price
    assert abs(realized_pricing.dirty_price - expected_dirty) < 1e-10
    assert abs(realized_pricing.accrued_interest - expected_accrued) < 1e-10


def test_explicit_cashflow_schedule_is_used_for_amortizing_bonds():
    pricer = ChinaBondPricer()
    terms = BondTerms(
        code="AMORT.IB",
        name="Synthetic amortizer",
        issue_date=date(2020, 1, 1),
        maturity_date=date(2023, 1, 1),
        coupon_rate=0.03,
        coupon_frequency=1,
        rate_type=RateType.FIXED,
        explicit_cashflows=(
            ExplicitCashflow(payment_date=date(2021, 1, 1), amount=33.0, interest_amount=3.0, principal_amount=30.0),
            ExplicitCashflow(payment_date=date(2022, 1, 1), amount=32.1, interest_amount=2.1, principal_amount=30.0),
            ExplicitCashflow(payment_date=date(2023, 1, 1), amount=41.2, interest_amount=1.2, principal_amount=40.0),
        ),
    )

    settlement_date = date(2021, 6, 30)
    ytm = 0.028
    pricing = pricer.price_from_ytm(terms, ytm, settlement_date, CFETS_CNBD)

    period_days = (date(2022, 1, 1) - date(2021, 1, 1)).days
    stub = (date(2022, 1, 1) - settlement_date).days / period_days
    expected_dirty = 32.1 / ((1.0 + ytm) ** stub) + 41.2 / ((1.0 + ytm) ** (stub + 1.0))
    expected_accrued = 2.1 * (settlement_date - date(2021, 1, 1)).days / period_days

    assert abs(pricing.dirty_price - expected_dirty) < 1e-10
    assert abs(pricing.accrued_interest - expected_accrued) < 1e-10
    assert abs(pricing.clean_price - (expected_dirty - expected_accrued)) < 1e-10
