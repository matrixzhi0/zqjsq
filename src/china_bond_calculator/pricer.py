from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import QuantLib as ql

from .conventions import ChinaBondConvention, DayCountConvention, PBOC_YTM
from .curve import ZeroCurve
from .models import BondTerms, BusinessDayAdjustment, CalendarName, ExplicitCashflow, PaymentDateMode, PricingResult


@dataclass(frozen=True)
class Cashflow:
    contract_date: date
    payment_date: date
    amount: float


def to_ql_date(value: date) -> ql.Date:
    return ql.Date(value.day, value.month, value.year)


def to_py_date(value: ql.Date) -> date:
    return date(value.year(), value.month(), value.dayOfMonth())


class ChinaBondPricer:
    def settlement_date(self, terms: BondTerms, trade_date: date) -> date:
        if terms.settlement_lag == 0:
            return trade_date
        return trade_date + timedelta(days=terms.settlement_lag)

    def build_schedule(self, terms: BondTerms) -> list[date]:
        if terms.is_zero_coupon:
            return [terms.issue_date, terms.maturity_date]

        frequency_map = {
            1: ql.Period(ql.Annual),
            2: ql.Period(ql.Semiannual),
            4: ql.Period(ql.Quarterly),
            12: ql.Period(ql.Monthly),
        }
        if terms.coupon_frequency not in frequency_map:
            raise ValueError(f"Unsupported coupon frequency: {terms.coupon_frequency}")

        schedule = ql.Schedule(
            to_ql_date(terms.issue_date),
            to_ql_date(terms.maturity_date),
            frequency_map[terms.coupon_frequency],
            ql.NullCalendar(),
            ql.Unadjusted,
            ql.Unadjusted,
            ql.DateGeneration.Backward,
            False,
            to_ql_date(terms.first_coupon_date) if terms.first_coupon_date else ql.Date(),
            to_ql_date(terms.last_coupon_date) if terms.last_coupon_date else ql.Date(),
        )
        dates = [to_py_date(item) for item in schedule]
        if dates[0] != terms.issue_date:
            dates.insert(0, terms.issue_date)
        if dates[-1] != terms.maturity_date:
            dates.append(terms.maturity_date)
        return sorted(set(dates))

    def build_payment_schedule(self, terms: BondTerms) -> list[date]:
        if terms.is_zero_coupon:
            contract_date = terms.maturity_date
            return [self._payment_date_for_contract_date(terms, contract_date)]

        return [
            self._payment_date_for_contract_date(terms, contract_date)
            for contract_date in self.build_schedule(terms)[1:]
        ]

    def accrued_interest(
        self,
        terms: BondTerms,
        settlement_date: date,
        convention: ChinaBondConvention = PBOC_YTM,
    ) -> float:
        if terms.explicit_cashflows:
            return self._explicit_schedule_accrued_interest(terms, settlement_date)
        if settlement_date <= terms.issue_date or settlement_date >= terms.maturity_date:
            return 0.0
        if terms.is_zero_coupon:
            return self._zero_coupon_accrued_interest(terms, settlement_date)

        previous_coupon, next_coupon = self._coupon_bracket(terms, settlement_date)
        period_days = (next_coupon - previous_coupon).days
        accrued_days = (settlement_date - previous_coupon).days
        coupon_amount = self._coupon_amount(terms)
        if convention.day_count != DayCountConvention.PBOC_ACTUAL_ACTUAL:
            year_fraction = self._actual_actual_isda(previous_coupon, settlement_date)
            return terms.face_amount * terms.coupon_rate * year_fraction
        return coupon_amount * accrued_days / period_days

    def price_from_ytm(
        self,
        terms: BondTerms,
        ytm: float,
        settlement_date: date,
        convention: ChinaBondConvention = PBOC_YTM,
    ) -> PricingResult:
        dirty_price = self._dirty_price_from_ytm(terms, ytm, settlement_date, convention)
        accrued = self.accrued_interest(terms, settlement_date, convention)
        clean_price = dirty_price - accrued
        modified_duration = self.modified_duration_from_ytm(terms, ytm, settlement_date, convention)
        convexity = self.convexity_from_ytm(terms, ytm, settlement_date, convention)
        dv01 = modified_duration * dirty_price / 10000.0
        return PricingResult(
            code=terms.code,
            settlement_date=settlement_date,
            clean_price=clean_price,
            dirty_price=dirty_price,
            accrued_interest=accrued,
            ytm=ytm,
            modified_duration=modified_duration,
            dv01=dv01,
            convexity=convexity,
            metadata={"convention": convention.name.value},
        )

    def clean_price_from_ytm(
        self,
        terms: BondTerms,
        ytm: float,
        settlement_date: date,
        convention: ChinaBondConvention = PBOC_YTM,
    ) -> float:
        dirty_price = self._dirty_price_from_ytm(terms, ytm, settlement_date, convention)
        accrued = self.accrued_interest(terms, settlement_date, convention)
        return dirty_price - accrued

    def ytm_from_clean_price(
        self,
        terms: BondTerms,
        clean_price: float,
        settlement_date: date,
        convention: ChinaBondConvention = PBOC_YTM,
        lower_bound: float = -0.05,
        upper_bound: float = 0.20,
        tolerance: float = 1e-12,
        max_iter: int = 200,
    ) -> float:
        target_dirty = clean_price + self.accrued_interest(terms, settlement_date, convention)
        low = lower_bound
        high = upper_bound
        low_value = self._dirty_price_from_ytm(terms, low, settlement_date, convention) - target_dirty
        high_value = self._dirty_price_from_ytm(terms, high, settlement_date, convention) - target_dirty

        expansions = 0
        while low_value * high_value > 0 and expansions < 20:
            high += 0.10
            high_value = self._dirty_price_from_ytm(terms, high, settlement_date, convention) - target_dirty
            expansions += 1

        if low_value * high_value > 0:
            raise RuntimeError("Unable to bracket YTM for the supplied clean price")

        for _ in range(max_iter):
            mid = 0.5 * (low + high)
            mid_value = self._dirty_price_from_ytm(terms, mid, settlement_date, convention) - target_dirty
            if abs(mid_value) < tolerance:
                return mid
            if low_value * mid_value <= 0:
                high = mid
                high_value = mid_value
            else:
                low = mid
                low_value = mid_value
        return 0.5 * (low + high)

    def price_from_curve(
        self,
        terms: BondTerms,
        settlement_date: date,
        curve: ZeroCurve,
        convention: ChinaBondConvention = PBOC_YTM,
    ) -> PricingResult:
        dirty_price = 0.0
        for cashflow in self._remaining_cashflows(terms, settlement_date):
            t = self._year_fraction(settlement_date, cashflow.payment_date, convention.day_count)
            dirty_price += cashflow.amount * curve.discount_factor(t)
        accrued = self.accrued_interest(terms, settlement_date, convention)
        clean_price = dirty_price - accrued
        implied_ytm = self.ytm_from_clean_price(terms, clean_price, settlement_date, convention)
        modified_duration = self.modified_duration_from_ytm(terms, implied_ytm, settlement_date, convention)
        convexity = self.convexity_from_ytm(terms, implied_ytm, settlement_date, convention)
        dv01 = modified_duration * dirty_price / 10000.0
        return PricingResult(
            code=terms.code,
            settlement_date=settlement_date,
            clean_price=clean_price,
            dirty_price=dirty_price,
            accrued_interest=accrued,
            ytm=implied_ytm,
            modified_duration=modified_duration,
            dv01=dv01,
            convexity=convexity,
            metadata={"convention": convention.name.value, "pricing_mode": "curve"},
        )

    def modified_duration_from_ytm(
        self,
        terms: BondTerms,
        ytm: float,
        settlement_date: date,
        convention: ChinaBondConvention = PBOC_YTM,
    ) -> float:
        bump = convention.risk_bump_bp / 10000.0
        dirty = self._dirty_price_from_ytm(terms, ytm, settlement_date, convention)
        if dirty == 0.0:
            return 0.0
        dirty_up = self._dirty_price_from_ytm(terms, ytm + bump, settlement_date, convention)
        dirty_down = self._dirty_price_from_ytm(terms, ytm - bump, settlement_date, convention)
        return -(dirty_up - dirty_down) / (2.0 * bump * dirty)

    def convexity_from_ytm(
        self,
        terms: BondTerms,
        ytm: float,
        settlement_date: date,
        convention: ChinaBondConvention = PBOC_YTM,
    ) -> float:
        bump = convention.risk_bump_bp / 10000.0
        dirty = self._dirty_price_from_ytm(terms, ytm, settlement_date, convention)
        if dirty == 0.0:
            return 0.0
        dirty_up = self._dirty_price_from_ytm(terms, ytm + bump, settlement_date, convention)
        dirty_down = self._dirty_price_from_ytm(terms, ytm - bump, settlement_date, convention)
        return (dirty_up + dirty_down - 2.0 * dirty) / (dirty * bump * bump)

    def _dirty_price_from_ytm(
        self,
        terms: BondTerms,
        ytm: float,
        settlement_date: date,
        convention: ChinaBondConvention,
    ) -> float:
        if terms.explicit_cashflows:
            return self._explicit_schedule_dirty_price_from_ytm(terms, ytm, settlement_date)
        if terms.is_zero_coupon:
            return self._zero_coupon_dirty_price_from_ytm(terms, ytm, settlement_date, convention)

        remaining = self._remaining_cashflows(terms, settlement_date)
        if not remaining:
            return 0.0

        previous_coupon, next_coupon = self._coupon_bracket(terms, settlement_date)
        period_days = max((next_coupon - previous_coupon).days, 1)
        period_rate = ytm / terms.coupon_frequency
        dirty = 0.0
        exponent = max((remaining[0].payment_date - settlement_date).days, 0) / period_days
        dirty += remaining[0].amount / ((1.0 + period_rate) ** exponent)
        for previous_cashflow, cashflow in zip(remaining, remaining[1:]):
            contract_period_days = max((cashflow.contract_date - previous_cashflow.contract_date).days, 1)
            exponent += max((cashflow.payment_date - previous_cashflow.payment_date).days, 0) / contract_period_days
            dirty += cashflow.amount / ((1.0 + period_rate) ** exponent)
        return dirty

    def _zero_coupon_dirty_price_from_ytm(
        self,
        terms: BondTerms,
        ytm: float,
        settlement_date: date,
        convention: ChinaBondConvention,
    ) -> float:
        payment_date = self._payment_date_for_contract_date(terms, terms.maturity_date)
        if settlement_date >= payment_date:
            return 0.0
        remaining_days = max((payment_date - settlement_date).days, 0)
        year_fraction = remaining_days / 365.0
        return terms.face_amount / (1.0 + ytm * year_fraction)

    def _remaining_cashflows(self, terms: BondTerms, settlement_date: date) -> list[Cashflow]:
        if terms.explicit_cashflows:
            cashflows: list[Cashflow] = []
            for cashflow in terms.explicit_cashflows:
                if cashflow.payment_date <= settlement_date:
                    continue
                contract_date = cashflow.contract_date if cashflow.contract_date is not None else cashflow.payment_date
                cashflows.append(
                    Cashflow(
                        contract_date=contract_date,
                        payment_date=cashflow.payment_date,
                        amount=cashflow.amount,
                    )
                )
            return cashflows
        if terms.is_zero_coupon:
            payment_date = self._payment_date_for_contract_date(terms, terms.maturity_date)
            if settlement_date >= payment_date:
                return []
            return [Cashflow(contract_date=terms.maturity_date, payment_date=payment_date, amount=terms.face_amount)]

        coupon_amount = self._coupon_amount(terms)
        cashflows: list[Cashflow] = []
        accrual_schedule = self.build_schedule(terms)
        payment_schedule = self.build_payment_schedule(terms)
        for contract_date, payment_date in zip(accrual_schedule[1:], payment_schedule):
            if payment_date <= settlement_date:
                continue
            amount = coupon_amount
            if contract_date == terms.maturity_date:
                amount += terms.face_amount
            cashflows.append(Cashflow(contract_date=contract_date, payment_date=payment_date, amount=amount))
        return cashflows

    def _coupon_bracket(self, terms: BondTerms, settlement_date: date) -> tuple[date, date]:
        if terms.explicit_cashflows:
            previous_payment_date, next_cashflow = self._explicit_cashflow_bracket(terms, settlement_date)
            return previous_payment_date, next_cashflow.payment_date
        schedule = self.build_schedule(terms)
        if settlement_date >= schedule[-1]:
            if len(schedule) == 1:
                return schedule[0], schedule[0]
            return schedule[-2], schedule[-1]
        previous_coupon = schedule[0]
        next_coupon = schedule[-1]
        for left, right in zip(schedule, schedule[1:]):
            if settlement_date <= left:
                previous_coupon = left
                next_coupon = right
                break
            if left <= settlement_date < right:
                previous_coupon = left
                next_coupon = right
                break
            if settlement_date == right:
                previous_coupon = right
                index = schedule.index(right)
                next_coupon = schedule[min(index + 1, len(schedule) - 1)]
                break
        if previous_coupon == next_coupon:
            next_coupon = min(previous_coupon + timedelta(days=365), terms.maturity_date)
        return previous_coupon, next_coupon

    def _coupon_amount(self, terms: BondTerms) -> float:
        if terms.is_zero_coupon:
            return 0.0
        return terms.face_amount * terms.coupon_rate / terms.coupon_frequency

    def _zero_coupon_accrued_interest(self, terms: BondTerms, settlement_date: date) -> float:
        if terms.coupon_rate == 0.0:
            return 0.0
        elapsed_days = max((settlement_date - terms.issue_date).days - 1, 0)
        return terms.face_amount * terms.coupon_rate * elapsed_days / 365.0

    def _payment_date_for_contract_date(self, terms: BondTerms, contract_date: date) -> date:
        if contract_date in terms.payment_date_overrides:
            return terms.payment_date_overrides[contract_date]
        if terms.payment_date_mode == PaymentDateMode.CONTRACT:
            return contract_date
        return self._adjust_business_day(contract_date, terms)

    def _explicit_schedule_dirty_price_from_ytm(
        self,
        terms: BondTerms,
        ytm: float,
        settlement_date: date,
    ) -> float:
        if terms.coupon_frequency <= 0:
            raise ValueError("explicit cashflow pricing requires a positive coupon frequency")
        future_rows = [cashflow for cashflow in terms.explicit_cashflows if cashflow.payment_date > settlement_date]
        if not future_rows:
            return 0.0

        previous_payment_date, next_cashflow = self._explicit_cashflow_bracket(terms, settlement_date)
        period_days = max((next_cashflow.payment_date - previous_payment_date).days, 1)
        period_rate = ytm / terms.coupon_frequency
        if period_rate <= -1.0:
            raise ValueError("invalid period rate")

        dirty = 0.0
        stub = max((next_cashflow.payment_date - settlement_date).days, 0) / period_days
        for index, cashflow in enumerate(future_rows):
            exponent = stub + index
            dirty += cashflow.amount / ((1.0 + period_rate) ** exponent)
        return dirty

    def _explicit_schedule_accrued_interest(self, terms: BondTerms, settlement_date: date) -> float:
        if settlement_date <= terms.issue_date or not terms.explicit_cashflows:
            return 0.0
        future_rows = [cashflow for cashflow in terms.explicit_cashflows if cashflow.payment_date > settlement_date]
        if not future_rows:
            return 0.0
        previous_payment_date, next_cashflow = self._explicit_cashflow_bracket(terms, settlement_date)
        period_days = max((next_cashflow.payment_date - previous_payment_date).days, 1)
        if next_cashflow.interest_amount <= 0.0 or settlement_date <= previous_payment_date:
            return 0.0
        accrued_days = max((settlement_date - previous_payment_date).days, 0)
        return next_cashflow.interest_amount * accrued_days / period_days

    def _explicit_cashflow_bracket(self, terms: BondTerms, settlement_date: date) -> tuple[date, ExplicitCashflow]:
        previous_payment_date = terms.issue_date
        next_cashflow = terms.explicit_cashflows[-1]
        for cashflow in terms.explicit_cashflows:
            if cashflow.payment_date <= settlement_date:
                previous_payment_date = cashflow.payment_date
                continue
            next_cashflow = cashflow
            break
        return previous_payment_date, next_cashflow

    def _adjust_business_day(self, value: date, terms: BondTerms) -> date:
        if terms.business_day_adjustment == BusinessDayAdjustment.UNADJUSTED:
            return value

        calendar = self._ql_calendar(terms.calendar)
        if calendar is None:
            return value

        adjustment_map = {
            BusinessDayAdjustment.FOLLOWING: ql.Following,
            BusinessDayAdjustment.MODIFIED_FOLLOWING: ql.ModifiedFollowing,
            BusinessDayAdjustment.PRECEDING: ql.Preceding,
        }
        convention = adjustment_map.get(terms.business_day_adjustment)
        if convention is None:
            return value
        return to_py_date(calendar.adjust(to_ql_date(value), convention))

    @staticmethod
    def _ql_calendar(name: CalendarName):
        if name == CalendarName.CHINA_IB:
            return ql.China(ql.China.IB)
        return None

    def _year_fraction(self, start: date, end: date, day_count: DayCountConvention) -> float:
        if day_count == DayCountConvention.PBOC_ACTUAL_ACTUAL:
            return self._actual_actual_isda(start, end)
        return self._actual_actual_isda(start, end)

    def _actual_actual_isda(self, start: date, end: date) -> float:
        if start >= end:
            return 0.0
        total = 0.0
        cursor = start
        while cursor < end:
            year_end = date(cursor.year + 1, 1, 1)
            segment_end = min(year_end, end)
            denominator = 366.0 if self._is_leap_year(cursor.year) else 365.0
            total += (segment_end - cursor).days / denominator
            cursor = segment_end
        return total

    @staticmethod
    def _is_leap_year(year: int) -> bool:
        return year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
