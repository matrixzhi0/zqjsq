from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class MarketConvention(str, Enum):
    PBOC_YTM = "pboc_ytm"
    CFETS_CNBD = "cfets_cnbd"


class DayCountConvention(str, Enum):
    PBOC_ACTUAL_ACTUAL = "pboc_actual_actual"
    ISDA_ACTUAL_ACTUAL = "isda_actual_actual"


class CompoundingConvention(str, Enum):
    PERIODIC = "periodic"
    ANNUAL = "annual"
    CONTINUOUS = "continuous"


@dataclass(frozen=True)
class ChinaBondConvention:
    name: MarketConvention
    day_count: DayCountConvention
    risk_bump_bp: float = 1.0
    clean_price_quote: bool = True
    yield_compounding: CompoundingConvention = CompoundingConvention.PERIODIC
    notes: str = ""


PBOC_YTM = ChinaBondConvention(
    name=MarketConvention.PBOC_YTM,
    day_count=DayCountConvention.PBOC_ACTUAL_ACTUAL,
    risk_bump_bp=1.0,
    clean_price_quote=True,
    yield_compounding=CompoundingConvention.PERIODIC,
    notes="Periodic coupon pricing with TS/TY-style actual/actual accrual.",
)


CFETS_CNBD = ChinaBondConvention(
    name=MarketConvention.CFETS_CNBD,
    day_count=DayCountConvention.PBOC_ACTUAL_ACTUAL,
    risk_bump_bp=1.0,
    clean_price_quote=True,
    yield_compounding=CompoundingConvention.PERIODIC,
    notes="CFETS clean/dirty price relation and modified-duration style risk output.",
)
