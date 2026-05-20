from __future__ import annotations

from datetime import date

from china_bond_calculator.models import BondTerms
from china_bond_calculator.research.calculator_adapter import build_code_reference_dates, calculate_ytm_diagnostics


def test_build_code_reference_dates_keeps_latest_trade_date() -> None:
    reference_dates = build_code_reference_dates(
        [
            ("240215.IB", date(2024, 1, 10)),
            ("240215.IB", date(2024, 2, 5)),
            ("240220.IB", date(2024, 1, 12)),
        ]
    )

    assert reference_dates == {
        "240215.IB": date(2024, 2, 5),
        "240220.IB": date(2024, 1, 12),
    }


def test_calculate_ytm_diagnostics_returns_consistent_fixed_bond_measures() -> None:
    terms = BondTerms(
        code="TEST.IB",
        issue_date=date(2024, 1, 1),
        maturity_date=date(2029, 1, 1),
        coupon_rate=0.022,
        coupon_frequency=1,
        settlement_lag=1,
    )

    diagnostics = calculate_ytm_diagnostics(
        terms=terms,
        settlement_date=date(2026, 1, 1),
        yield_pct=2.05,
    )

    assert diagnostics.clean_price > 0.0
    assert diagnostics.dirty_price >= diagnostics.clean_price
    assert diagnostics.accrued_interest >= 0.0
    assert diagnostics.modified_duration > 0.0
    assert diagnostics.dv01 > 0.0
