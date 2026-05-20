from __future__ import annotations

from datetime import date

from china_bond_calculator.curve import CurveNode, ZeroCurve
from china_bond_calculator.research.cdb_strategy_extensions import (
    build_date_map,
    compute_frn_eve_from_dv01,
    realized_cash_income,
    swap_annuity,
    swap_dv01_abs,
)


def test_realized_cash_income_sums_coupon_and_principal() -> None:
    coupon_income, principal_income = realized_cash_income(
        [
            {
                "cash_flows_date": date(2024, 2, 1),
                "accrued_interest_per_100": 0.45,
                "accrued_principal_per_100": 0.0,
            },
            {
                "cash_flows_date": date(2024, 5, 1),
                "accrued_interest_per_100": 0.50,
                "accrued_principal_per_100": 100.0,
            },
        ],
        start_date=date(2024, 1, 1),
        end_date=date(2024, 5, 1),
    )

    assert coupon_income == 0.95
    assert principal_income == 100.0


def test_compute_frn_eve_from_dv01_scales_linearly() -> None:
    eve_up, eve_down = compute_frn_eve_from_dv01(0.08, 225.0)

    assert eve_up == -18.0
    assert eve_down == 18.0


def test_swap_annuity_and_dv01_positive() -> None:
    curve = ZeroCurve(
        nodes=[
            CurveNode(0.25, 0.015),
            CurveNode(1.0, 0.016),
            CurveNode(3.0, 0.018),
            CurveNode(5.0, 0.02),
        ]
    )

    assert swap_annuity(5.0, curve) > 0.0
    assert swap_dv01_abs(5.0, curve) > 0.0


def test_build_date_map_groups_dates_by_code() -> None:
    mapping = build_date_map(
        {
            ("A", date(2024, 1, 2)): {},
            ("A", date(2024, 1, 3)): {},
            ("B", date(2024, 1, 5)): {},
        }
    )

    assert mapping["A"] == [date(2024, 1, 2), date(2024, 1, 3)]
    assert mapping["B"] == [date(2024, 1, 5)]
