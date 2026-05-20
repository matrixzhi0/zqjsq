from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from china_bond_calculator.wind_frn import parse_wset_cashflows, parse_wss_terms


def test_parse_wss_terms_maps_single_code_fields() -> None:
    terms = parse_wss_terms(
        wind_codes=["250213.IB"],
        fields=[
            "BASERATE",
            "SPREAD",
            "CMBIR",
            "ISSUE_FIRSTPRICEDATE",
            "COUPONRATE2",
            "BASERATE2",
            "SPREAD2",
            "INTERESTFLOOR",
        ],
        data=[
            ["1年期贷款市场报价利率(LPR)"],
            [-1.49],
            ["说明文本"],
            [datetime(2025, 1, 2)],
            [1.51],
            [3.10],
            [-1.49],
            [None],
        ],
        fetched_at=datetime(2026, 4, 9, 18, 0, 0),
    )

    assert len(terms) == 1
    assert terms[0].wind_code == "250213.IB"
    assert terms[0].base_rate == "1年期贷款市场报价利率(LPR)"
    assert terms[0].spread_pct == Decimal("-1.49")
    assert terms[0].issue_first_price_date == date(2025, 1, 2)
    assert terms[0].coupon_rate_pct == Decimal("1.51")


def test_parse_wset_cashflows_maps_rows() -> None:
    cashflows = parse_wset_cashflows(
        wind_code="240214.IB",
        fields=[
            "cash_flows_date",
            "accrued_interest_per_cny100par",
            "accrued_principal_per_cny100par",
            "cash_flows_per_cny100_par",
            "cf_type",
            "coupon_rate",
        ],
        data=[
            ["2024-04-15", "2024-07-15"],
            [0.5875, 0.5925],
            [0.0, 0.0],
            [0.5875, 0.5925],
            ["付息", "付息"],
            [2.35, 2.37],
        ],
        fetched_at=datetime(2026, 4, 9, 18, 0, 0),
    )

    assert len(cashflows) == 2
    assert cashflows[0].wind_code == "240214.IB"
    assert cashflows[0].cash_flows_date == date(2024, 4, 15)
    assert cashflows[0].coupon_rate_pct == Decimal("2.35")
    assert cashflows[1].cash_flows_per_100 == Decimal("0.5925")
