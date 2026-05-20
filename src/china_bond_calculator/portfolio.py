from __future__ import annotations

from datetime import date

from .conventions import ChinaBondConvention, PBOC_YTM
from .curve import ZeroCurve
from .models import (
    BondPosition,
    PortfolioPricingResult,
    PortfolioScenarioResult,
    PositionPricingResult,
    YieldScenario,
)
from .pricer import ChinaBondPricer


class PortfolioPricer:
    def __init__(self, bond_pricer: ChinaBondPricer | None = None) -> None:
        self.bond_pricer = bond_pricer or ChinaBondPricer()

    def price_positions_from_ytm(
        self,
        positions: list[BondPosition],
        settlement_date: date,
        convention: ChinaBondConvention = PBOC_YTM,
    ) -> PortfolioPricingResult:
        priced_positions: list[PositionPricingResult] = []
        for index, position in enumerate(positions):
            pricing = self.bond_pricer.price_from_ytm(
                terms=position.terms,
                ytm=position.base_ytm,
                settlement_date=settlement_date,
                convention=convention,
            )
            priced_positions.append(self._position_result(position, index, pricing))
        return self._aggregate_positions(priced_positions, settlement_date, convention)

    def price_positions_from_curve(
        self,
        positions: list[BondPosition],
        settlement_date: date,
        curve: ZeroCurve,
        convention: ChinaBondConvention = PBOC_YTM,
    ) -> PortfolioPricingResult:
        priced_positions: list[PositionPricingResult] = []
        for index, position in enumerate(positions):
            spread_bp = float(position.metadata.get("valuation_spread_bp", 0.0))
            pricing_curve = curve.with_valuation_spread(spread_bp / 10000.0) if spread_bp != 0.0 else curve
            pricing = self.bond_pricer.price_from_curve(
                terms=position.terms,
                settlement_date=settlement_date,
                curve=pricing_curve,
                convention=convention,
            )
            priced_positions.append(self._position_result(position, index, pricing))
        return self._aggregate_positions(priced_positions, settlement_date, convention)

    def _position_result(
        self,
        position: BondPosition,
        index: int,
        pricing,
    ) -> PositionPricingResult:
        scale = position.face_amount / position.terms.face_amount
        clean_value = pricing.clean_price * scale
        dirty_value = pricing.dirty_price * scale
        accrued_value = pricing.accrued_interest * scale
        dv01_value = pricing.dv01 * scale
        convexity_value = pricing.convexity * dirty_value
        return PositionPricingResult(
            position_id=position.position_id or f"{position.code}#{index + 1}",
            code=position.code,
            face_amount=position.face_amount,
            pricing=pricing,
            clean_value=clean_value,
            dirty_value=dirty_value,
            accrued_value=accrued_value,
            dv01_value=dv01_value,
            convexity_value=convexity_value,
            metadata=position.metadata,
        )

    def _aggregate_positions(
        self,
        priced_positions: list[PositionPricingResult],
        settlement_date: date,
        convention: ChinaBondConvention,
    ) -> PortfolioPricingResult:
        total_face_amount = 0.0
        total_clean_value = 0.0
        total_dirty_value = 0.0
        total_accrued_value = 0.0
        total_dv01 = 0.0
        total_convexity_value = 0.0
        for position in priced_positions:
            total_face_amount += position.face_amount
            total_clean_value += position.clean_value
            total_dirty_value += position.dirty_value
            total_accrued_value += position.accrued_value
            total_dv01 += position.dv01_value
            total_convexity_value += position.convexity_value

        weighted_modified_duration = 0.0
        weighted_convexity = 0.0
        if total_dirty_value != 0.0:
            weighted_modified_duration = total_dv01 * 10000.0 / total_dirty_value
            weighted_convexity = total_convexity_value / total_dirty_value

        return PortfolioPricingResult(
            settlement_date=settlement_date,
            positions=priced_positions,
            total_face_amount=total_face_amount,
            total_clean_value=total_clean_value,
            total_dirty_value=total_dirty_value,
            total_accrued_value=total_accrued_value,
            total_dv01=total_dv01,
            total_convexity_value=total_convexity_value,
            weighted_convexity=weighted_convexity,
            weighted_modified_duration=weighted_modified_duration,
            metadata={"convention": convention.name.value},
        )

    def apply_yield_scenario(
        self,
        positions: list[BondPosition],
        settlement_date: date,
        scenario: YieldScenario,
        convention: ChinaBondConvention = PBOC_YTM,
    ) -> PortfolioScenarioResult:
        base = self.price_positions_from_ytm(positions, settlement_date, convention)
        shocked_positions = [
            BondPosition(
                terms=position.terms,
                face_amount=position.face_amount,
                base_ytm=position.base_ytm + scenario.shift_bp_for(position) / 10000.0,
                position_id=position.position_id,
                metadata={**position.metadata, "scenario_shift_bp": scenario.shift_bp_for(position)},
            )
            for position in positions
        ]
        shocked = self.price_positions_from_ytm(shocked_positions, settlement_date, convention)
        return PortfolioScenarioResult(
            scenario=scenario,
            base=base,
            shocked=shocked,
            pnl_clean_value=shocked.total_clean_value - base.total_clean_value,
            pnl_dirty_value=shocked.total_dirty_value - base.total_dirty_value,
        )
