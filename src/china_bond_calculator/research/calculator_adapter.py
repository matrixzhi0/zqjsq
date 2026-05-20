from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable

import pymysql

from ..conventions import CFETS_CNBD
from ..data import BondDataRepository, CiopSnapshot, DatabaseConfig, FeatureSnapshot
from ..models import BondTerms, BusinessDayAdjustment, CalendarName, CouponDayCount, PaymentDateMode
from ..pricer import ChinaBondPricer


@dataclass(frozen=True)
class JoinedSnapshots:
    feature: FeatureSnapshot
    ciop: CiopSnapshot


@dataclass(frozen=True)
class CalculatorDiagnostics:
    clean_price: float
    dirty_price: float
    accrued_interest: float
    modified_duration: float
    dv01: float
    convexity: float


def build_code_reference_dates(code_trade_dates: Iterable[tuple[str, date]]) -> dict[str, date]:
    reference_dates: dict[str, date] = {}
    for code, trade_date in code_trade_dates:
        current = reference_dates.get(code)
        if current is None or trade_date > current:
            reference_dates[code] = trade_date
    return reference_dates


def load_terms_map_for_code_dates(
    *,
    config: DatabaseConfig,
    code_trade_dates: dict[str, date],
) -> dict[str, BondTerms]:
    if not code_trade_dates:
        return {}

    snapshots = load_joined_snapshots(config=config, code_trade_dates=code_trade_dates)
    local_info, primary_info = load_static_reference_rows(config=config, codes=sorted(code_trade_dates))
    repository = BondDataRepository(config)
    repository.preload_explicit_cashflow_schedules()

    terms_map: dict[str, BondTerms] = {}
    for code, trade_date in code_trade_dates.items():
        snapshot = snapshots.get(code)
        local_row = local_info.get(code)
        primary_row = primary_info.get(code)
        if snapshot is not None:
            inferred_maturity_date, inferred_original_tenor_years = repository.infer_maturity_date(snapshot.feature)
            if primary_row is not None:
                primary_issue = repository._build_primary_issue_snapshot(  # noqa: SLF001 - reused existing matcher
                    row=primary_row,
                    feature=snapshot.feature,
                    inferred_maturity_date=inferred_maturity_date,
                    inferred_original_tenor_years=inferred_original_tenor_years,
                )
                try:
                    terms, _, _, _ = repository.build_terms_from_snapshots(
                        feature=snapshot.feature,
                        ciop=snapshot.ciop,
                        primary_issue=primary_issue,
                        inferred_maturity_date=inferred_maturity_date,
                        inferred_original_tenor_years=inferred_original_tenor_years,
                    )
                    terms_map[code] = terms
                    continue
                except (LookupError, RuntimeError, ValueError):
                    pass
            if local_row is not None:
                explicit_schedule = repository.lookup_explicit_cashflow_schedule(code)
                issue_date = local_row.get("CARRYDATE") or local_row.get("ISSUE_FIRSTISSUE") or snapshot.feature.issue_date
                maturity_date = local_row.get("MATURITYDATE") or inferred_maturity_date
                coupon_rate_pct = (
                    float(local_row["COUPONRATE"])
                    if local_row.get("COUPONRATE") is not None
                    else snapshot.feature.coupon_rate_pct
                )
                coupon_frequency = (
                    int(float(local_row["INTERESTFREQUENCY"]))
                    if local_row.get("INTERESTFREQUENCY") not in (None, 0)
                    else 1
                )
                is_interbank_market = code.upper().endswith(".IB")
                terms_map[code] = BondTerms(
                    code=code,
                    name=local_row.get("SEC_NAME") or snapshot.feature.bond_short_name,
                    issue_date=issue_date,
                    maturity_date=maturity_date,
                    coupon_rate=coupon_rate_pct / 100.0,
                    coupon_frequency=coupon_frequency,
                    settlement_lag=1 if is_interbank_market else 0,
                    face_amount=100.0,
                    rate_type=repository.infer_rate_type(snapshot.feature, None),
                    day_count=CouponDayCount.ACTUAL_ACTUAL,
                    business_day_adjustment=BusinessDayAdjustment.FOLLOWING
                    if is_interbank_market
                    else BusinessDayAdjustment.UNADJUSTED,
                    calendar=CalendarName.CHINA_IB if is_interbank_market else CalendarName.NONE,
                    market=snapshot.feature.trade_market,
                    issuer_name=local_row.get("ISSUERUPDATED") or snapshot.feature.issuer_name,
                    bond_type=snapshot.feature.bond_type_cfets,
                    payment_date_mode=PaymentDateMode.EXPECTED,
                    explicit_cashflows=explicit_schedule.cashflows if explicit_schedule else (),
                    original_tenor_years=float(local_row["TERM"]) if local_row.get("TERM") is not None else None,
                    source_table="local_gov_bond_basic_info",
                    metadata={
                        "trade_date": snapshot.feature.trade_date.isoformat(),
                        "static_source": "local_gov_bond_basic_info",
                        "has_explicit_cashflows": explicit_schedule is not None,
                    },
                )
                continue
            try:
                terms, _, _, _ = repository.build_terms_from_snapshots(
                    feature=snapshot.feature,
                    ciop=snapshot.ciop,
                )
                terms_map[code] = terms
                continue
            except (LookupError, RuntimeError, ValueError):
                pass
        try:
            terms_map[code] = repository.build_sample(code=code, trade_date=trade_date).terms
        except LookupError:
            continue
    return terms_map


def load_joined_snapshots(
    *,
    config: DatabaseConfig,
    code_trade_dates: dict[str, date],
) -> dict[str, JoinedSnapshots]:
    if not code_trade_dates:
        return {}

    codes = sorted(code_trade_dates)
    min_trade_date = min(code_trade_dates.values())
    max_trade_date = max(code_trade_dates.values())
    snapshots: dict[str, JoinedSnapshots] = {}

    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        with conn.cursor() as cur:
            for chunk in _chunked(codes, size=500):
                placeholders = ",".join(["%s"] * len(chunk))
                sql = f"""
                    SELECT
                        f.windcode AS code,
                        f.trade_date,
                        f.coupon_rate_pct,
                        f.remaining_term_years,
                        f.issue_date,
                        f.bond_short_name,
                        f.bond_type_cfets,
                        f.rate_type,
                        f.issuer_name,
                        f.trade_market,
                        c.YIELD_CNBD,
                        c.NET_CNBD,
                        c.MODIDURA_CNBD,
                        c.CNVXTY_CNBD,
                        c.VOBP_CNBD
                    FROM ibh_fct_bond_daily_features f
                    JOIN ciop c
                      ON c.code = f.windcode
                     AND c.date = f.trade_date
                    WHERE f.windcode IN ({placeholders})
                      AND f.trade_date BETWEEN %s AND %s
                      AND f.coupon_rate_pct IS NOT NULL
                      AND c.YIELD_CNBD IS NOT NULL
                      AND c.NET_CNBD IS NOT NULL
                """
                cur.execute(sql, [*chunk, min_trade_date, max_trade_date])
                for row in cur.fetchall():
                    code = str(row["code"])
                    if row["trade_date"] != code_trade_dates.get(code):
                        continue
                    snapshots[code] = JoinedSnapshots(
                        feature=FeatureSnapshot(
                            code=code,
                            trade_date=row["trade_date"],
                            coupon_rate_pct=float(row["coupon_rate_pct"]),
                            remaining_term_years=float(row["remaining_term_years"]),
                            issue_date=row["issue_date"],
                            bond_short_name=row.get("bond_short_name"),
                            bond_type_cfets=row.get("bond_type_cfets"),
                            rate_type=row.get("rate_type"),
                            issuer_name=row.get("issuer_name"),
                            trade_market=row.get("trade_market"),
                            raw=row,
                        ),
                        ciop=CiopSnapshot(
                            code=code,
                            trade_date=row["trade_date"],
                            yield_pct=float(row["YIELD_CNBD"]),
                            net_price=float(row["NET_CNBD"]),
                            modified_duration=float(row.get("MODIDURA_CNBD") or 0.0),
                            convexity=float(row.get("CNVXTY_CNBD") or 0.0),
                            vobp=float(row.get("VOBP_CNBD") or 0.0),
                            raw=row,
                        ),
                    )
    return snapshots


def load_static_reference_rows(
    *,
    config: DatabaseConfig,
    codes: list[str],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    local_info: dict[str, dict[str, Any]] = {}
    primary_info: dict[str, dict[str, Any]] = {}
    if not codes:
        return local_info, primary_info

    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        with conn.cursor() as cur:
            for chunk in _chunked(codes, size=500):
                placeholders = ",".join(["%s"] * len(chunk))
                cur.execute(
                    f"""
                    SELECT `index`, SEC_NAME, ISSUERUPDATED, CARRYDATE, ISSUE_FIRSTISSUE, MATURITYDATE, TERM,
                           COUPONRATE, INTERESTFREQUENCY
                    FROM local_gov_bond_basic_info
                    WHERE `index` IN ({placeholders})
                    """,
                    chunk,
                )
                for row in cur.fetchall():
                    local_info[row["index"]] = row
                cur.execute(
                    f"""
                    SELECT windcode, bondshortname, issuername, issuesartdate, paydate, intereststartdate, duedate,
                           bondterm, payinterestnum, issueprice, parvalue,
                           COALESCE(weightedrate, incomeratio) AS coupon_rate_pct,
                           ratetype, listplace, bond_type
                    FROM wind_bond_issue_primary
                    WHERE windcode IN ({placeholders})
                    """,
                    chunk,
                )
                for row in cur.fetchall():
                    primary_info[row["windcode"]] = row
    return local_info, primary_info


def calculate_ytm_diagnostics(
    *,
    terms: BondTerms,
    settlement_date: date,
    yield_pct: float,
    pricer: ChinaBondPricer | None = None,
) -> CalculatorDiagnostics:
    pricing_pricer = pricer or ChinaBondPricer()
    pricing = pricing_pricer.price_from_ytm(
        terms=terms,
        ytm=yield_pct / 100.0,
        settlement_date=settlement_date,
        convention=CFETS_CNBD,
    )
    return CalculatorDiagnostics(
        clean_price=pricing.clean_price,
        dirty_price=pricing.dirty_price,
        accrued_interest=pricing.accrued_interest,
        modified_duration=pricing.modified_duration,
        dv01=pricing.dv01,
        convexity=pricing.convexity,
    )


def _chunked(values: list[str], *, size: int) -> list[list[str]]:
    return [values[index : index + size] for index in range(0, len(values), size)]
