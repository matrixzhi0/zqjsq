import os
from datetime import date

import pytest

from china_bond_calculator.conventions import CFETS_CNBD
from china_bond_calculator.data import BondDataRepository, DatabaseConfig
from china_bond_calculator.portfolio import PortfolioPricer
from china_bond_calculator.pricer import ChinaBondPricer


pytestmark = pytest.mark.integration


def test_live_sample_matches_ciop_reasonably():
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 to run live database checks")

    repository = BondDataRepository(DatabaseConfig.from_env_or_file())
    sample = repository.build_sample(code="809239.IB", trade_date=date(2025, 6, 30))

    pricer = ChinaBondPricer()
    pricing = pricer.price_from_ytm(
        terms=sample.terms,
        ytm=sample.ciop.yield_decimal,
        settlement_date=sample.feature.trade_date,
        convention=CFETS_CNBD,
    )

    assert abs(pricing.clean_price - sample.ciop.net_price) < 0.12
    assert abs(pricing.modified_duration - sample.ciop.modified_duration) < 0.40
    assert abs(pricing.dv01 - sample.ciop.vobp) < 0.01


def test_live_positions_can_be_built_and_aggregated():
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 to run live database checks")

    repository = BondDataRepository(DatabaseConfig.from_env_or_file())
    positions = repository.build_positions(
        holdings={"809239.IB": 1000000.0, "809236.IB": 500000.0},
        trade_date=date(2025, 6, 30),
    )
    portfolio = PortfolioPricer().price_positions_from_ytm(positions, date(2025, 6, 30), CFETS_CNBD)

    assert len(positions) == 2
    assert portfolio.total_face_amount == 1500000.0
    assert portfolio.total_dirty_value > 0.0
    assert portfolio.total_dv01 > 0.0


def test_primary_issue_prefers_exact_code_match():
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 to run live database checks")

    repository = BondDataRepository(DatabaseConfig.from_env_or_file())
    sample = repository.build_sample(code="180011.IB", trade_date=date(2025, 5, 13))

    assert sample.primary_issue is not None
    assert sample.primary_issue.primary_code == "180011.IB"
    assert sample.terms.coupon_frequency == 2


def test_discount_bill_is_treated_as_zero_coupon():
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 to run live database checks")

    repository = BondDataRepository(DatabaseConfig.from_env_or_file())
    sample = repository.build_sample(code="259916.IB", trade_date=date(2025, 5, 23))

    assert sample.terms.is_zero_coupon
    assert sample.terms.coupon_frequency == 0


def test_loaded_local_gov_cashflow_schedule_is_used():
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 to run live database checks")

    repository = BondDataRepository(DatabaseConfig.from_env_or_file())
    sample = repository.build_sample(code="1905238.IB", trade_date=date(2024, 1, 18))

    assert len(sample.terms.explicit_cashflows) > 0

    pricing = ChinaBondPricer().price_from_ytm(
        terms=sample.terms,
        ytm=sample.ciop.yield_decimal,
        settlement_date=sample.feature.trade_date,
        convention=CFETS_CNBD,
    )

    assert abs(pricing.clean_price - sample.ciop.net_price) < 0.02
    assert abs(pricing.modified_duration - sample.ciop.modified_duration) < 0.02
    assert abs(pricing.dv01 - sample.ciop.vobp) < 0.01
