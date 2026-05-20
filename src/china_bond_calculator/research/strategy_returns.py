from __future__ import annotations

import calendar
import csv
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pymysql

from ..conventions import CFETS_CNBD
from ..data import DatabaseConfig
from ..models import BondTerms
from ..pricer import ChinaBondPricer
from .calculator_adapter import build_code_reference_dates, load_terms_map_for_code_dates


@dataclass(frozen=True)
class FairValueCandidate:
    trade_date: date
    code: str
    issuer_bucket: str
    bond_short_name: str | None
    issuer_name: str | None
    remaining_term_years: float
    observed_yield_pct: float
    benchmark_yield_pct: float
    basic_info_source: str


@dataclass(frozen=True)
class StrategySelection:
    strategy_family: str
    issuer_bucket: str
    target_tenor_label: str
    target_tenor_years: float
    trade_date: date
    code: str
    bond_short_name: str | None
    issuer_name: str | None
    remaining_term_years: float
    observed_yield_pct: float
    benchmark_yield_pct: float
    selection_term_gap_years: float
    basic_info_source: str


@dataclass(frozen=True)
class StrategyReturnRecord:
    strategy_family: str
    issuer_bucket: str
    target_tenor_label: str
    horizon_label: str
    code: str
    bond_short_name: str | None
    issuer_name: str | None
    basic_info_source: str
    start_date: date
    target_end_date: date
    realized_end_date: date
    holding_days: int
    selection_term_gap_years: float
    start_yield_pct: float
    end_yield_pct: float
    yield_change_bp: float
    start_dirty_price: float
    end_dirty_price: float
    coupon_income: float
    principal_income: float
    cash_income: float
    coupon_return: float
    price_return: float
    gross_hpr: float
    transaction_cost_return: float
    excess_return: float
    annualized_hpr: float

    def to_row(self) -> dict[str, Any]:
        return {
            "strategy_family": self.strategy_family,
            "issuer_bucket": self.issuer_bucket,
            "target_tenor_label": self.target_tenor_label,
            "horizon_label": self.horizon_label,
            "code": self.code,
            "bond_short_name": self.bond_short_name,
            "issuer_name": self.issuer_name,
            "basic_info_source": self.basic_info_source,
            "start_date": self.start_date.isoformat(),
            "target_end_date": self.target_end_date.isoformat(),
            "realized_end_date": self.realized_end_date.isoformat(),
            "holding_days": self.holding_days,
            "selection_term_gap_years": round(self.selection_term_gap_years, 8),
            "start_yield_pct": round(self.start_yield_pct, 8),
            "end_yield_pct": round(self.end_yield_pct, 8),
            "yield_change_bp": round(self.yield_change_bp, 8),
            "start_dirty_price": round(self.start_dirty_price, 8),
            "end_dirty_price": round(self.end_dirty_price, 8),
            "coupon_income": round(self.coupon_income, 8),
            "principal_income": round(self.principal_income, 8),
            "cash_income": round(self.cash_income, 8),
            "coupon_return": round(self.coupon_return, 8),
            "price_return": round(self.price_return, 8),
            "gross_hpr": round(self.gross_hpr, 8),
            "transaction_cost_return": round(self.transaction_cost_return, 8),
            "excess_return": round(self.excess_return, 8),
            "annualized_hpr": round(self.annualized_hpr, 8),
        }


def parse_tenor_label(label: str) -> float:
    token = label.strip().upper()
    if token.endswith("M"):
        return int(token[:-1]) / 12.0
    if token.endswith("Y"):
        return float(int(token[:-1]))
    if token == "0D":
        return 0.0
    raise ValueError(f"Unsupported tenor label: {label}")


def add_months(value: date, months: int) -> date:
    year = value.year + (value.month - 1 + months) // 12
    month = (value.month - 1 + months) % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def horizon_to_months(label: str) -> int:
    token = label.strip().upper()
    if not token.endswith("M"):
        raise ValueError(f"Unsupported horizon label: {label}")
    return int(token[:-1])


def load_fair_value_candidates(csv_path: Path) -> list[FairValueCandidate]:
    candidates: list[FairValueCandidate] = []
    with csv_path.open("r", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            candidates.append(
                FairValueCandidate(
                    trade_date=date.fromisoformat(row["trade_date"]),
                    code=row["code"],
                    issuer_bucket=row["issuer_bucket"],
                    bond_short_name=row.get("bond_short_name") or None,
                    issuer_name=row.get("issuer_name") or None,
                    remaining_term_years=float(row["remaining_term_years"]),
                    observed_yield_pct=float(row["observed_yield_pct"]),
                    benchmark_yield_pct=float(row["benchmark_yield_pct"]),
                    basic_info_source=row.get("basic_info_source") or "",
                )
            )
    return candidates


def select_candidates(
    *,
    candidates: list[FairValueCandidate],
    roll_tenors: list[str],
    long_tenors: list[str],
) -> list[StrategySelection]:
    grouped: dict[tuple[date, str], list[FairValueCandidate]] = {}
    for candidate in candidates:
        grouped.setdefault((candidate.trade_date, candidate.issuer_bucket), []).append(candidate)

    selections: list[StrategySelection] = []
    for (trade_date, issuer_bucket), bucket_candidates in grouped.items():
        for strategy_family, tenor_labels in (
            ("roll_short", roll_tenors),
            ("long_fixed", long_tenors),
        ):
            for tenor_label in tenor_labels:
                target_years = parse_tenor_label(tenor_label)
                chosen = min(
                    bucket_candidates,
                    key=lambda item: (abs(item.remaining_term_years - target_years), item.code),
                )
                selections.append(
                    StrategySelection(
                        strategy_family=strategy_family,
                        issuer_bucket=issuer_bucket,
                        target_tenor_label=tenor_label,
                        target_tenor_years=target_years,
                        trade_date=trade_date,
                        code=chosen.code,
                        bond_short_name=chosen.bond_short_name,
                        issuer_name=chosen.issuer_name,
                        remaining_term_years=chosen.remaining_term_years,
                        observed_yield_pct=chosen.observed_yield_pct,
                        benchmark_yield_pct=chosen.benchmark_yield_pct,
                        selection_term_gap_years=abs(chosen.remaining_term_years - target_years),
                        basic_info_source=chosen.basic_info_source,
                    )
                )
    return selections


def build_fixed_strategy_return_panel(
    *,
    config: DatabaseConfig,
    fair_value_csv: Path,
    horizons: list[str],
    roll_tenors: list[str],
    long_tenors: list[str],
    transaction_cost_bp: dict[str, float],
) -> list[StrategyReturnRecord]:
    candidates = load_fair_value_candidates(fair_value_csv)
    selections = select_candidates(candidates=candidates, roll_tenors=roll_tenors, long_tenors=long_tenors)
    selected_codes = sorted({selection.code for selection in selections})
    if not selected_codes:
        return []

    max_horizon_months = max(horizon_to_months(label) for label in horizons)
    start_date = min(selection.trade_date for selection in selections)
    end_date = add_months(max(selection.trade_date for selection in selections), max_horizon_months)

    ciop_history = load_ciop_history(config=config, codes=selected_codes, start_date=start_date, end_date=end_date)
    code_dates = build_code_dates_map(ciop_history)
    reference_dates = build_code_reference_dates((selection.code, selection.trade_date) for selection in selections)
    terms_map = load_terms_map(config=config, codes=selected_codes, reference_dates=reference_dates)
    pricer = ChinaBondPricer()

    records: list[StrategyReturnRecord] = []
    for selection in selections:
        terms = terms_map.get(selection.code)
        if terms is None:
            continue

        start_row = ciop_history.get((selection.code, selection.trade_date))
        if start_row is None:
            continue
        start_pricing = pricer.price_from_ytm(
            terms=terms,
            ytm=float(start_row["YIELD_CNBD"]) / 100.0,
            settlement_date=selection.trade_date,
            convention=CFETS_CNBD,
        )
        available_dates = code_dates.get(selection.code)
        if not available_dates:
            continue

        for horizon_label in horizons:
            target_end_date = add_months(selection.trade_date, horizon_to_months(horizon_label))
            realized_end_date = resolve_nearest_exit_date(available_dates, selection.trade_date, target_end_date)
            if realized_end_date is None:
                continue
            end_row = ciop_history.get((selection.code, realized_end_date))
            if end_row is None:
                continue
            end_pricing = pricer.price_from_ytm(
                terms=terms,
                ytm=float(end_row["YIELD_CNBD"]) / 100.0,
                settlement_date=realized_end_date,
                convention=CFETS_CNBD,
            )
            coupon_income, principal_income = realized_cashflows(pricer=pricer, terms=terms, start_date=selection.trade_date, end_date=realized_end_date)
            cash_income = coupon_income + principal_income
            price_return = (end_pricing.dirty_price - start_pricing.dirty_price) / start_pricing.dirty_price
            coupon_return = cash_income / start_pricing.dirty_price
            gross_hpr = price_return + coupon_return
            tc_return = (2.0 * transaction_cost_bp.get(selection.issuer_bucket, 0.0)) / 10000.0
            excess_return = gross_hpr - tc_return
            holding_days = (realized_end_date - selection.trade_date).days
            annualized_hpr = gross_hpr * (365.2425 / holding_days) if holding_days > 0 else 0.0
            records.append(
                StrategyReturnRecord(
                    strategy_family=selection.strategy_family,
                    issuer_bucket=selection.issuer_bucket,
                    target_tenor_label=selection.target_tenor_label,
                    horizon_label=horizon_label,
                    code=selection.code,
                    bond_short_name=selection.bond_short_name,
                    issuer_name=selection.issuer_name,
                    basic_info_source=selection.basic_info_source,
                    start_date=selection.trade_date,
                    target_end_date=target_end_date,
                    realized_end_date=realized_end_date,
                    holding_days=holding_days,
                    selection_term_gap_years=selection.selection_term_gap_years,
                    start_yield_pct=float(start_row["YIELD_CNBD"]),
                    end_yield_pct=float(end_row["YIELD_CNBD"]),
                    yield_change_bp=(float(end_row["YIELD_CNBD"]) - float(start_row["YIELD_CNBD"])) * 100.0,
                    start_dirty_price=start_pricing.dirty_price,
                    end_dirty_price=end_pricing.dirty_price,
                    coupon_income=coupon_income,
                    principal_income=principal_income,
                    cash_income=cash_income,
                    coupon_return=coupon_return,
                    price_return=price_return,
                    gross_hpr=gross_hpr,
                    transaction_cost_return=tc_return,
                    excess_return=excess_return,
                    annualized_hpr=annualized_hpr,
                )
            )
    return records


def load_ciop_history(
    *,
    config: DatabaseConfig,
    codes: list[str],
    start_date: date,
    end_date: date,
) -> dict[tuple[str, date], dict[str, Any]]:
    rows: dict[tuple[str, date], dict[str, Any]] = {}
    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        with conn.cursor() as cur:
            for chunk in chunked(codes, size=500):
                placeholders = ",".join(["%s"] * len(chunk))
                sql = f"""
                    SELECT code, date, YIELD_CNBD, NET_CNBD
                    FROM ciop
                    WHERE code IN ({placeholders})
                      AND date BETWEEN %s AND %s
                      AND YIELD_CNBD IS NOT NULL
                      AND NET_CNBD IS NOT NULL
                """
                cur.execute(sql, [*chunk, start_date, end_date])
                for row in cur.fetchall():
                    rows[(row["code"], row["date"])] = row
    return rows


def load_terms_map(
    *,
    config: DatabaseConfig,
    codes: list[str],
    reference_dates: dict[str, date] | None = None,
) -> dict[str, BondTerms]:
    if reference_dates is None:
        reference_dates = load_latest_trade_dates(config=config, codes=codes)
    else:
        missing_codes = [code for code in codes if code not in reference_dates]
        if missing_codes:
            reference_dates = {
                **reference_dates,
                **load_latest_trade_dates(config=config, codes=missing_codes),
            }
    return load_terms_map_for_code_dates(config=config, code_trade_dates=reference_dates)


def load_latest_trade_dates(
    *,
    config: DatabaseConfig,
    codes: list[str],
) -> dict[str, date]:
    if not codes:
        return {}
    values: dict[str, date] = {}
    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        with conn.cursor() as cur:
            for chunk in chunked(codes, size=500):
                placeholders = ",".join(["%s"] * len(chunk))
                sql = f"""
                    SELECT windcode, MAX(trade_date) AS trade_date
                    FROM ibh_fct_bond_daily_features
                    WHERE windcode IN ({placeholders})
                    GROUP BY windcode
                """
                cur.execute(sql, chunk)
                for row in cur.fetchall():
                    values[row["windcode"]] = row["trade_date"]
    return values


def realized_cashflows(
    *,
    pricer: ChinaBondPricer,
    terms: BondTerms,
    start_date: date,
    end_date: date,
) -> tuple[float, float]:
    coupon_income = 0.0
    principal_income = 0.0
    if terms.explicit_cashflows:
        for cashflow in terms.explicit_cashflows:
            if start_date < cashflow.payment_date <= end_date:
                coupon_income += float(cashflow.interest_amount)
                principal_income += float(cashflow.principal_amount)
        return coupon_income, principal_income

    for cashflow in pricer._remaining_cashflows(terms, start_date):  # noqa: SLF001 - reused internal schedule generator
        if cashflow.payment_date > end_date:
            continue
        if cashflow.payment_date == terms.maturity_date:
            principal_income += terms.face_amount
            coupon_income += max(cashflow.amount - terms.face_amount, 0.0)
        else:
            coupon_income += cashflow.amount
    return coupon_income, principal_income


def build_code_dates_map(ciop_history: dict[tuple[str, date], dict[str, Any]]) -> dict[str, list[date]]:
    mapping: dict[str, list[date]] = {}
    for code, obs_date in ciop_history:
        mapping.setdefault(code, []).append(obs_date)
    for dates in mapping.values():
        dates.sort()
    return mapping


def resolve_nearest_exit_date(code_dates: list[date], start_date: date, target_end_date: date) -> date | None:
    filtered = [value for value in code_dates if value > start_date]
    if not filtered:
        return None
    index = bisect_left(filtered, target_end_date)
    candidates: list[date] = []
    if index < len(filtered):
        candidates.append(filtered[index])
    if index > 0:
        candidates.append(filtered[index - 1])
    if not candidates:
        return None
    return min(candidates, key=lambda item: (abs((item - target_end_date).days), item))


def chunked(values: list[str], *, size: int) -> list[list[str]]:
    return [values[index : index + size] for index in range(0, len(values), size)]


def summarize_strategy_panel(records: list[StrategyReturnRecord]) -> dict[str, Any]:
    bucket_counts: dict[str, int] = {}
    strategy_counts: dict[str, int] = {}
    for record in records:
        bucket_counts[record.issuer_bucket] = bucket_counts.get(record.issuer_bucket, 0) + 1
        strategy_counts[record.strategy_family] = strategy_counts.get(record.strategy_family, 0) + 1
    return {
        "row_count": len(records),
        "bucket_counts": bucket_counts,
        "strategy_counts": strategy_counts,
        "min_start_date": min((record.start_date for record in records), default=None),
        "max_start_date": max((record.start_date for record in records), default=None),
    }
