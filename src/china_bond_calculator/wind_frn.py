from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any


FRN_TERM_FIELDS: tuple[str, ...] = (
    "baserate",
    "spread",
    "cmbir",
    "issue_firstpricedate",
    "couponrate2",
    "baserate2",
    "spread2",
    "interestfloor",
)


@dataclass(frozen=True)
class WindFRNTerm:
    wind_code: str
    base_rate: str | None
    spread_pct: Decimal | None
    base_rate_description: str | None
    issue_first_price_date: date | None
    coupon_rate_pct: Decimal | None
    base_rate_level_pct: Decimal | None
    spread_level_pct: Decimal | None
    interest_floor_pct: Decimal | None
    fetched_at: datetime


@dataclass(frozen=True)
class WindFRNCashflow:
    wind_code: str
    cash_flows_date: date
    accrued_interest_per_100: Decimal | None
    accrued_principal_per_100: Decimal | None
    cash_flows_per_100: Decimal | None
    cf_type: str | None
    coupon_rate_pct: Decimal | None
    fetched_at: datetime


def parse_wss_terms(
    *,
    wind_codes: list[str],
    fields: list[str],
    data: list[list[Any]],
    fetched_at: datetime | None = None,
) -> list[WindFRNTerm]:
    if fetched_at is None:
        fetched_at = datetime.now()
    if len(fields) != len(data):
        raise ValueError(f"Wind WSS shape mismatch: {len(fields)} fields vs {len(data)} arrays")
    if any(len(values) != len(wind_codes) for values in data):
        raise ValueError("Wind WSS field array length does not match wind_codes length")

    field_map = {field.upper(): values for field, values in zip(fields, data, strict=True)}
    terms: list[WindFRNTerm] = []
    for index, wind_code in enumerate(wind_codes):
        terms.append(
            WindFRNTerm(
                wind_code=wind_code,
                base_rate=_to_text(field_map.get("BASERATE", [None] * len(wind_codes))[index]),
                spread_pct=_to_decimal(field_map.get("SPREAD", [None] * len(wind_codes))[index]),
                base_rate_description=_to_text(field_map.get("CMBIR", [None] * len(wind_codes))[index]),
                issue_first_price_date=_to_date(
                    field_map.get("ISSUE_FIRSTPRICEDATE", [None] * len(wind_codes))[index]
                ),
                coupon_rate_pct=_to_decimal(field_map.get("COUPONRATE2", [None] * len(wind_codes))[index]),
                base_rate_level_pct=_to_decimal(field_map.get("BASERATE2", [None] * len(wind_codes))[index]),
                spread_level_pct=_to_decimal(field_map.get("SPREAD2", [None] * len(wind_codes))[index]),
                interest_floor_pct=_to_decimal(field_map.get("INTERESTFLOOR", [None] * len(wind_codes))[index]),
                fetched_at=fetched_at,
            )
        )
    return terms


def parse_wset_cashflows(
    *,
    wind_code: str,
    fields: list[str],
    data: list[list[Any]],
    fetched_at: datetime | None = None,
) -> list[WindFRNCashflow]:
    if fetched_at is None:
        fetched_at = datetime.now()
    if len(fields) != len(data):
        raise ValueError(f"Wind WSET shape mismatch: {len(fields)} fields vs {len(data)} arrays")
    if not data:
        return []
    row_count = len(data[0])
    if any(len(values) != row_count for values in data):
        raise ValueError("Wind WSET field array length mismatch")

    rows: list[WindFRNCashflow] = []
    for row_index in range(row_count):
        row = {field: values[row_index] for field, values in zip(fields, data, strict=True)}
        cash_flows_date = _to_date(row.get("cash_flows_date"))
        if cash_flows_date is None:
            continue
        rows.append(
            WindFRNCashflow(
                wind_code=wind_code,
                cash_flows_date=cash_flows_date,
                accrued_interest_per_100=_to_decimal(row.get("accrued_interest_per_cny100par")),
                accrued_principal_per_100=_to_decimal(row.get("accrued_principal_per_cny100par")),
                cash_flows_per_100=_to_decimal(row.get("cash_flows_per_cny100_par")),
                cf_type=_to_text(row.get("cf_type")),
                coupon_rate_pct=_to_decimal(row.get("coupon_rate")),
                fetched_at=fetched_at,
            )
        )
    return rows


def frn_term_to_row(term: WindFRNTerm) -> dict[str, Any]:
    return {
        "wind_code": term.wind_code,
        "base_rate": term.base_rate,
        "spread_pct": term.spread_pct,
        "base_rate_description": term.base_rate_description,
        "issue_first_price_date": term.issue_first_price_date,
        "coupon_rate_pct": term.coupon_rate_pct,
        "base_rate_level_pct": term.base_rate_level_pct,
        "spread_level_pct": term.spread_level_pct,
        "interest_floor_pct": term.interest_floor_pct,
        "fetched_at": term.fetched_at,
    }


def frn_cashflow_to_row(cashflow: WindFRNCashflow) -> dict[str, Any]:
    return {
        "wind_code": cashflow.wind_code,
        "cash_flows_date": cashflow.cash_flows_date,
        "accrued_interest_per_100": cashflow.accrued_interest_per_100,
        "accrued_principal_per_100": cashflow.accrued_principal_per_100,
        "cash_flows_per_100": cashflow.cash_flows_per_100,
        "cf_type": cashflow.cf_type,
        "coupon_rate_pct": cashflow.coupon_rate_pct,
        "fetched_at": cashflow.fetched_at,
    }


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _to_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _to_date(value: Any) -> date | None:
    if value in (None, "", "1899-12-30"):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    return date.fromisoformat(text)
