from __future__ import annotations

import argparse
import json
import math
import os
import heapq
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pymysql

from china_bond_calculator.conventions import CFETS_CNBD
from china_bond_calculator.data import BondDataRepository, CiopSnapshot, DatabaseConfig, FeatureSnapshot
from china_bond_calculator.models import BondTerms, RateType
from china_bond_calculator.pricer import ChinaBondPricer


SUPPORTED_RATE_TYPE = "固定利率"


@dataclass(frozen=True)
class AggregatedCashflow:
    payment_date: date
    payable_interest: float
    payable_principal: float
    cash_flow: float


@dataclass
class WorstTracker:
    limit: int = 20
    _counter: int = 0
    _heap: list[tuple[float, int, dict[str, Any]]] = field(default_factory=list)

    def add(self, score: float, payload: dict[str, Any]) -> None:
        self._counter += 1
        item = (abs(score), self._counter, payload)
        if len(self._heap) < self.limit:
            heapq.heappush(self._heap, item)
            return
        if item[0] > self._heap[0][0]:
            heapq.heapreplace(self._heap, item)

    def as_sorted_list(self) -> list[dict[str, Any]]:
        return [payload for _, _, payload in sorted(self._heap, key=lambda item: item[0], reverse=True)]


@dataclass
class ModelStats:
    count: int = 0
    clean_abs: list[float] = field(default_factory=list)
    duration_abs: list[float] = field(default_factory=list)
    dv01_abs: list[float] = field(default_factory=list)
    convexity_abs: list[float] = field(default_factory=list)
    worst_clean: WorstTracker = field(default_factory=WorstTracker)
    worst_duration: WorstTracker = field(default_factory=WorstTracker)
    worst_dv01: WorstTracker = field(default_factory=WorstTracker)

    def add(
        self,
        clean_diff: float,
        duration_diff: float,
        dv01_diff: float,
        convexity_diff: float,
        payload: dict[str, Any],
    ) -> None:
        self.count += 1
        self.clean_abs.append(abs(clean_diff))
        self.duration_abs.append(abs(duration_diff))
        self.dv01_abs.append(abs(dv01_diff))
        self.convexity_abs.append(abs(convexity_diff))
        self.worst_clean.add(clean_diff, payload)
        self.worst_duration.add(duration_diff, payload)
        self.worst_dv01.add(dv01_diff, payload)

    def as_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "clean_price": summarize(self.clean_abs),
            "duration": summarize(self.duration_abs),
            "dv01": summarize(self.dv01_abs),
            "convexity": summarize(self.convexity_abs),
            "worst_clean": self.worst_clean.as_sorted_list(),
            "worst_duration": self.worst_duration.as_sorted_list(),
            "worst_dv01": self.worst_dv01.as_sorted_list(),
        }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backtest loaded Wind cashflow bonds against ciop.")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--host", default=os.getenv("BOND_DB_HOST"))
    parser.add_argument("--user", default=os.getenv("BOND_DB_USER"))
    parser.add_argument("--password", default=os.getenv("BOND_DB_PASSWORD"))
    parser.add_argument("--database", default=os.getenv("BOND_DB_NAME", "finance"))
    parser.add_argument("--trade-date")
    parser.add_argument("--start-date")
    parser.add_argument("--end-date")
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--output",
        default="artifacts/backtest_loaded_cashflow_bonds.json",
    )
    return parser.parse_args()


def build_query(args: argparse.Namespace) -> tuple[str, list[Any]]:
    sql = """
        SELECT
            f.windcode,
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
        JOIN (
            SELECT DISTINCT wind_code
            FROM wind_local_gov_bond_cashflow
        ) wcf
          ON wcf.wind_code = f.windcode
        WHERE f.coupon_rate_pct IS NOT NULL
    """
    params: list[Any] = []
    if args.trade_date:
        sql += " AND f.trade_date = %s"
        params.append(args.trade_date)
    if args.start_date:
        sql += " AND f.trade_date >= %s"
        params.append(args.start_date)
    if args.end_date:
        sql += " AND f.trade_date <= %s"
        params.append(args.end_date)
    sql += " ORDER BY f.trade_date, f.windcode"
    if args.limit is not None:
        sql += " LIMIT %s"
        params.append(args.limit)
    return sql, params


def load_cashflow_map(config: DatabaseConfig) -> dict[str, dict[str, Any]]:
    sql = """
        SELECT
            wind_code,
            cashflow_date,
            SUM(COALESCE(payable_interest, 0)) AS payable_interest,
            SUM(COALESCE(payable_principal, 0)) AS payable_principal,
            SUM(COALESCE(cash_flow, 0)) AS cash_flow,
            MAX(interest_frequency) AS interest_frequency,
            MAX(sec_name) AS sec_name
        FROM wind_local_gov_bond_cashflow
        GROUP BY wind_code, cashflow_date
        ORDER BY wind_code, cashflow_date
    """
    mapping: dict[str, dict[str, Any]] = {}
    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            for row in cur.fetchall():
                code = row["wind_code"]
                info = mapping.setdefault(
                    code,
                    {
                        "interest_frequency": int(row["interest_frequency"]) if row["interest_frequency"] is not None else None,
                        "sec_name": row.get("sec_name"),
                        "rows": [],
                    },
                )
                info["rows"].append(
                    AggregatedCashflow(
                        payment_date=row["cashflow_date"],
                        payable_interest=float(row["payable_interest"]),
                        payable_principal=float(row["payable_principal"]),
                        cash_flow=float(row["cash_flow"]),
                    )
                )
    return mapping


def summarize(values: list[float]) -> dict[str, float]:
    if not values:
        return {"count": 0, "mean": 0.0, "p50": 0.0, "p90": 0.0, "p99": 0.0, "max": 0.0}
    sorted_values = sorted(values)
    return {
        "count": len(sorted_values),
        "mean": sum(sorted_values) / len(sorted_values),
        "p50": percentile(sorted_values, 0.50),
        "p90": percentile(sorted_values, 0.90),
        "p99": percentile(sorted_values, 0.99),
        "max": sorted_values[-1],
    }


def percentile(sorted_values: list[float], q: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = q * (len(sorted_values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


def build_terms(
    repository: BondDataRepository,
    feature: FeatureSnapshot,
    ciop: CiopSnapshot,
) -> tuple[BondTerms, float]:
    maturity_date, original_tenor = repository.infer_maturity_date(feature)
    frequency, fit_error = repository.infer_coupon_frequency(feature, ciop, maturity_date)
    terms = BondTerms(
        code=feature.code,
        name=feature.bond_short_name,
        issue_date=feature.issue_date,
        maturity_date=maturity_date,
        coupon_rate=feature.coupon_rate_pct / 100.0,
        coupon_frequency=frequency,
        rate_type=RateType.ZERO if feature.coupon_rate_pct == 0.0 else RateType.FIXED,
        issuer_name=feature.issuer_name,
        bond_type=feature.bond_type_cfets,
        market=feature.trade_market,
        original_tenor_years=original_tenor,
        source_table="ibh_fct_bond_daily_features",
        metadata={"frequency_fit_error": fit_error},
    )
    return terms, fit_error


def schedule_price_from_ytm(
    cashflows: list[AggregatedCashflow],
    settlement_date: date,
    ytm: float,
    frequency: int,
    issue_date: date,
    bump_bp: float,
) -> dict[str, float]:
    if frequency <= 0:
        raise ValueError("schedule pricing requires a positive coupon frequency")
    future_rows = [row for row in cashflows if row.payment_date > settlement_date]
    if not future_rows:
        raise ValueError("no future cashflows remain")

    previous_date = issue_date
    next_row = future_rows[0]
    for row in cashflows:
        if row.payment_date <= settlement_date:
            previous_date = row.payment_date
            continue
        next_row = row
        break

    period_days = (next_row.payment_date - previous_date).days
    if period_days <= 0:
        raise ValueError("invalid coupon bracket from cashflow schedule")

    def dirty_price(rate: float) -> float:
        period_rate = rate / frequency
        if period_rate <= -1.0:
            raise ValueError("invalid period rate")
        stub = (next_row.payment_date - settlement_date).days / period_days
        total = 0.0
        for index, row in enumerate(future_rows):
            exponent = stub + index
            total += row.cash_flow / ((1.0 + period_rate) ** exponent)
        return total

    accrued = 0.0
    if settlement_date > previous_date and next_row.payable_interest > 0.0:
        accrued = next_row.payable_interest * (settlement_date - previous_date).days / period_days

    dirty = dirty_price(ytm)
    clean = dirty - accrued
    bump = bump_bp / 10000.0
    dirty_up = dirty_price(ytm + bump)
    dirty_down = dirty_price(ytm - bump)
    modified_duration = 0.0 if dirty == 0.0 else -(dirty_up - dirty_down) / (2.0 * bump * dirty)
    convexity = 0.0 if dirty == 0.0 else (dirty_up + dirty_down - 2.0 * dirty) / (dirty * bump * bump)
    dv01 = modified_duration * dirty / 10000.0

    future_principal_events = sum(1 for row in future_rows if row.payable_principal > 0.0)
    return {
        "clean_price": clean,
        "dirty_price": dirty,
        "accrued_interest": accrued,
        "modified_duration": modified_duration,
        "convexity": convexity,
        "dv01": dv01,
        "future_principal_events": float(future_principal_events),
    }


def main() -> None:
    args = parse_args()
    started_at = time.time()
    if args.db_config or not (args.host and args.user and args.password):
        config = DatabaseConfig.from_env_or_file(args.db_config)
    else:
        config = DatabaseConfig(host=args.host, user=args.user, password=args.password, database=args.database)
    repository = BondDataRepository(config)
    pricer = ChinaBondPricer()
    cashflow_map = load_cashflow_map(config)
    sql, params = build_query(args)

    current_stats = ModelStats()
    schedule_stats = ModelStats()
    schedule_better_clean = 0
    schedule_better_duration = 0
    schedule_better_dv01 = 0
    unsupported_counts: dict[str, int] = {}
    exception_counts: dict[str, int] = {}
    improvement_examples: list[dict[str, Any]] = []
    processed_rows = 0
    deduped_rows = 0

    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.SSDictCursor,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            seen_keys: set[tuple[str, date]] = set()
            for row in cur:
                processed_rows += 1
                dedupe_key = (row["windcode"], row["trade_date"])
                if dedupe_key in seen_keys:
                    continue
                seen_keys.add(dedupe_key)
                deduped_rows += 1

                rate_type = row["rate_type"] or "UNKNOWN"
                if rate_type != SUPPORTED_RATE_TYPE:
                    unsupported_counts[rate_type] = unsupported_counts.get(rate_type, 0) + 1
                    continue

                feature = FeatureSnapshot(
                    code=row["windcode"],
                    trade_date=row["trade_date"],
                    coupon_rate_pct=float(row["coupon_rate_pct"]),
                    remaining_term_years=float(row["remaining_term_years"]),
                    issue_date=row["issue_date"],
                    bond_short_name=row.get("bond_short_name"),
                    bond_type_cfets=row.get("bond_type_cfets"),
                    rate_type=rate_type,
                    issuer_name=row.get("issuer_name"),
                    trade_market=row.get("trade_market"),
                    raw={},
                )
                ciop = CiopSnapshot(
                    code=row["windcode"],
                    trade_date=row["trade_date"],
                    yield_pct=float(row["YIELD_CNBD"]),
                    net_price=float(row["NET_CNBD"]),
                    modified_duration=float(row["MODIDURA_CNBD"]),
                    convexity=float(row["CNVXTY_CNBD"]),
                    vobp=float(row["VOBP_CNBD"]),
                    raw={},
                )

                try:
                    terms, fit_error = build_terms(repository, feature, ciop)
                    current = pricer.price_from_ytm(
                        terms=terms,
                        ytm=ciop.yield_decimal,
                        settlement_date=feature.trade_date,
                        convention=CFETS_CNBD,
                    )
                    cashflow_info = cashflow_map.get(feature.code)
                    if cashflow_info is None:
                        raise LookupError(f"missing cashflow rows for {feature.code}")
                    frequency = cashflow_info["interest_frequency"] or terms.coupon_frequency
                    schedule = schedule_price_from_ytm(
                        cashflows=cashflow_info["rows"],
                        settlement_date=feature.trade_date,
                        ytm=ciop.yield_decimal,
                        frequency=frequency,
                        issue_date=terms.issue_date,
                        bump_bp=CFETS_CNBD.risk_bump_bp,
                    )
                except Exception as exc:  # noqa: BLE001
                    message = f"{type(exc).__name__}: {str(exc)}"
                    exception_counts[message] = exception_counts.get(message, 0) + 1
                    continue

                base_payload = {
                    "code": feature.code,
                    "trade_date": feature.trade_date.isoformat(),
                    "bond_short_name": feature.bond_short_name,
                    "bond_type": feature.bond_type_cfets,
                    "issuer_name": feature.issuer_name,
                    "inferred_frequency": terms.coupon_frequency,
                    "cashflow_frequency": frequency,
                    "frequency_fit_error": fit_error,
                    "ciop_net_price": ciop.net_price,
                    "ciop_duration": ciop.modified_duration,
                    "ciop_dv01": ciop.vobp,
                    "future_principal_events": int(schedule["future_principal_events"]),
                }

                current_clean_diff = current.clean_price - ciop.net_price
                current_duration_diff = current.modified_duration - ciop.modified_duration
                current_dv01_diff = current.dv01 - ciop.vobp
                current_convexity_diff = current.convexity - ciop.convexity
                current_stats.add(
                    current_clean_diff,
                    current_duration_diff,
                    current_dv01_diff,
                    current_convexity_diff,
                    {
                        **base_payload,
                        "model": "current_bullet",
                        "clean_price_diff": current_clean_diff,
                        "duration_diff": current_duration_diff,
                        "dv01_diff": current_dv01_diff,
                    },
                )

                schedule_clean_diff = schedule["clean_price"] - ciop.net_price
                schedule_duration_diff = schedule["modified_duration"] - ciop.modified_duration
                schedule_dv01_diff = schedule["dv01"] - ciop.vobp
                schedule_convexity_diff = schedule["convexity"] - ciop.convexity
                schedule_stats.add(
                    schedule_clean_diff,
                    schedule_duration_diff,
                    schedule_dv01_diff,
                    schedule_convexity_diff,
                    {
                        **base_payload,
                        "model": "wind_cashflow_schedule",
                        "clean_price_diff": schedule_clean_diff,
                        "duration_diff": schedule_duration_diff,
                        "dv01_diff": schedule_dv01_diff,
                    },
                )

                if abs(schedule_clean_diff) < abs(current_clean_diff):
                    schedule_better_clean += 1
                if abs(schedule_duration_diff) < abs(current_duration_diff):
                    schedule_better_duration += 1
                if abs(schedule_dv01_diff) < abs(current_dv01_diff):
                    schedule_better_dv01 += 1

                clean_improvement = abs(current_clean_diff) - abs(schedule_clean_diff)
                if clean_improvement > 0 and len(improvement_examples) < 20:
                    improvement_examples.append(
                        {
                            **base_payload,
                            "current_clean_price_diff": current_clean_diff,
                            "schedule_clean_price_diff": schedule_clean_diff,
                            "current_duration_diff": current_duration_diff,
                            "schedule_duration_diff": schedule_duration_diff,
                            "current_dv01_diff": current_dv01_diff,
                            "schedule_dv01_diff": schedule_dv01_diff,
                            "clean_abs_improvement": clean_improvement,
                        }
                    )

    report = {
        "filters": {
            "trade_date": args.trade_date,
            "start_date": args.start_date,
            "end_date": args.end_date,
            "limit": args.limit,
        },
        "summary": {
            "processed_rows": processed_rows,
            "deduped_rows": deduped_rows,
            "cashflow_codes_loaded": len(cashflow_map),
            "current_supported_rows": current_stats.count,
            "schedule_supported_rows": schedule_stats.count,
            "unsupported_counts": unsupported_counts,
            "exception_counts": exception_counts,
            "schedule_better_clean_rows": schedule_better_clean,
            "schedule_better_duration_rows": schedule_better_duration,
            "schedule_better_dv01_rows": schedule_better_dv01,
            "elapsed_seconds": time.time() - started_at,
        },
        "current_bullet_model": current_stats.as_dict(),
        "wind_cashflow_schedule_model": schedule_stats.as_dict(),
        "improvement_examples": sorted(
            improvement_examples,
            key=lambda row: row["clean_abs_improvement"],
            reverse=True,
        ),
    }

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"saved_report={output_path}")


if __name__ == "__main__":
    main()
