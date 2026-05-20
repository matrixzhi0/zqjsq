from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any


class RateType(str, Enum):
    FIXED = "fixed"
    ZERO = "zero"
    FLOATING = "floating"


class CouponDayCount(str, Enum):
    ACTUAL_ACTUAL = "actual_actual"
    ACTUAL_365 = "actual_365"
    THIRTY_360 = "30_360"


class BusinessDayAdjustment(str, Enum):
    UNADJUSTED = "unadjusted"
    FOLLOWING = "following"
    MODIFIED_FOLLOWING = "modified_following"
    PRECEDING = "preceding"


class CalendarName(str, Enum):
    CHINA_IB = "china_ib"
    NONE = "none"


class PaymentDateMode(str, Enum):
    CONTRACT = "contract"
    EXPECTED = "expected"
    REALIZED = "realized"


@dataclass(frozen=True)
class ExplicitCashflow:
    payment_date: date
    amount: float
    interest_amount: float = 0.0
    principal_amount: float = 0.0
    contract_date: date | None = None

    def __post_init__(self) -> None:
        if self.amount < 0:
            raise ValueError("explicit cashflow amount cannot be negative")
        if self.interest_amount < 0:
            raise ValueError("explicit cashflow interest_amount cannot be negative")
        if self.principal_amount < 0:
            raise ValueError("explicit cashflow principal_amount cannot be negative")
        if self.contract_date is not None and self.contract_date > self.payment_date:
            raise ValueError("contract_date cannot be later than payment_date")


@dataclass(frozen=True)
class BondTerms:
    code: str
    issue_date: date
    maturity_date: date
    coupon_rate: float
    coupon_frequency: int
    settlement_lag: int = 0
    face_amount: float = 100.0
    rate_type: RateType = RateType.FIXED
    day_count: CouponDayCount = CouponDayCount.ACTUAL_ACTUAL
    business_day_adjustment: BusinessDayAdjustment = BusinessDayAdjustment.UNADJUSTED
    calendar: CalendarName = CalendarName.NONE
    currency: str = "CNY"
    market: str | None = None
    issuer_name: str | None = None
    bond_type: str | None = None
    name: str | None = None
    issue_code: str | None = None
    issue_price: float | None = None
    first_coupon_date: date | None = None
    last_coupon_date: date | None = None
    payment_date_mode: PaymentDateMode = PaymentDateMode.EXPECTED
    payment_date_overrides: dict[date, date] = field(default_factory=dict)
    explicit_cashflows: tuple[ExplicitCashflow, ...] = field(default_factory=tuple)
    original_tenor_years: float | None = None
    source_table: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.maturity_date <= self.issue_date:
            raise ValueError("maturity_date must be later than issue_date")
        if self.face_amount <= 0:
            raise ValueError("face_amount must be positive")
        if self.settlement_lag < 0:
            raise ValueError("settlement_lag cannot be negative")
        if self.coupon_frequency < 0:
            raise ValueError("coupon_frequency cannot be negative")
        if self.coupon_rate < 0:
            raise ValueError("coupon_rate cannot be negative")
        if self.first_coupon_date is not None and self.first_coupon_date <= self.issue_date:
            raise ValueError("first_coupon_date must be later than issue_date")
        if self.last_coupon_date is not None and self.last_coupon_date > self.maturity_date:
            raise ValueError("last_coupon_date cannot be later than maturity_date")
        for contract_date, payment_date in self.payment_date_overrides.items():
            if payment_date < self.issue_date:
                raise ValueError("payment_date_overrides cannot point before issue_date")
            if contract_date < self.issue_date or contract_date > self.maturity_date:
                raise ValueError("payment_date_overrides keys must be within the contractual schedule")
        previous_payment_date: date | None = None
        for cashflow in self.explicit_cashflows:
            if cashflow.payment_date < self.issue_date:
                raise ValueError("explicit_cashflows cannot point before issue_date")
            if previous_payment_date is not None and cashflow.payment_date < previous_payment_date:
                raise ValueError("explicit_cashflows must be sorted by payment_date")
            previous_payment_date = cashflow.payment_date

    @property
    def is_zero_coupon(self) -> bool:
        return self.rate_type == RateType.ZERO or self.coupon_frequency == 0 or self.coupon_rate == 0.0


@dataclass(frozen=True)
class PricingResult:
    code: str
    settlement_date: date
    clean_price: float
    dirty_price: float
    accrued_interest: float
    ytm: float
    modified_duration: float
    dv01: float
    convexity: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BondPosition:
    terms: BondTerms
    face_amount: float
    base_ytm: float
    position_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.face_amount <= 0:
            raise ValueError("position face_amount must be positive")

    @property
    def code(self) -> str:
        return self.terms.code


@dataclass(frozen=True)
class PositionPricingResult:
    position_id: str
    code: str
    face_amount: float
    pricing: PricingResult
    clean_value: float
    dirty_value: float
    accrued_value: float
    dv01_value: float
    convexity_value: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PortfolioPricingResult:
    settlement_date: date
    positions: list[PositionPricingResult]
    total_face_amount: float
    total_clean_value: float
    total_dirty_value: float
    total_accrued_value: float
    total_dv01: float
    total_convexity_value: float
    weighted_convexity: float
    weighted_modified_duration: float
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class YieldScenario:
    name: str
    parallel_shift_bp: float = 0.0
    issuer_shifts_bp: dict[str, float] = field(default_factory=dict)
    code_shifts_bp: dict[str, float] = field(default_factory=dict)
    bond_type_shifts_bp: dict[str, float] = field(default_factory=dict)

    def shift_bp_for(self, position: BondPosition) -> float:
        shift = self.parallel_shift_bp
        shift += self.code_shifts_bp.get(position.code, 0.0)
        if position.terms.issuer_name is not None:
            shift += self.issuer_shifts_bp.get(position.terms.issuer_name, 0.0)
        if position.terms.bond_type is not None:
            shift += self.bond_type_shifts_bp.get(position.terms.bond_type, 0.0)
        return shift


@dataclass(frozen=True)
class PortfolioScenarioResult:
    scenario: YieldScenario
    base: PortfolioPricingResult
    shocked: PortfolioPricingResult
    pnl_clean_value: float
    pnl_dirty_value: float
