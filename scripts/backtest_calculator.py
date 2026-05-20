from __future__ import annotations

import argparse
import concurrent.futures
import heapq
import json
import os
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pymysql

from china_bond_calculator.conventions import CFETS_CNBD
from china_bond_calculator.data import BondDataRepository, CiopSnapshot, DatabaseConfig, FeatureSnapshot
from china_bond_calculator.models import RateType
from china_bond_calculator.pricer import ChinaBondPricer


SUPPORTED_RATE_TYPE = "\u56fa\u5b9a\u5229\u7387"
FLOATING_RATE_TYPE = "\u6d6e\u52a8\u5229\u7387"
STEPUP_RATE_TYPE = "\u7d2f\u8fdb\u5229\u7387"


@dataclass
class RunningMetric:
    count: int = 0
    sum_abs: float = 0.0
    max_abs: float = 0.0

    def add(self, value: float) -> None:
        absolute = abs(value)
        self.count += 1
        self.sum_abs += absolute
        if absolute > self.max_abs:
            self.max_abs = absolute

    def merge(self, other: "RunningMetric") -> None:
        self.count += other.count
        self.sum_abs += other.sum_abs
        if other.max_abs > self.max_abs:
            self.max_abs = other.max_abs

    @property
    def mean_abs(self) -> float:
        if self.count == 0:
            return 0.0
        return self.sum_abs / self.count


@dataclass
class GroupStats:
    count: int = 0
    clean_price_error: RunningMetric = field(default_factory=RunningMetric)
    duration_error: RunningMetric = field(default_factory=RunningMetric)
    dv01_error: RunningMetric = field(default_factory=RunningMetric)
    convexity_error: RunningMetric = field(default_factory=RunningMetric)
    exceptions: int = 0

    def add(self, clean_diff: float, duration_diff: float, dv01_diff: float, convexity_diff: float) -> None:
        self.count += 1
        self.clean_price_error.add(clean_diff)
        self.duration_error.add(duration_diff)
        self.dv01_error.add(dv01_diff)
        self.convexity_error.add(convexity_diff)

    def merge(self, other: "GroupStats") -> None:
        self.count += other.count
        self.clean_price_error.merge(other.clean_price_error)
        self.duration_error.merge(other.duration_error)
        self.dv01_error.merge(other.dv01_error)
        self.convexity_error.merge(other.convexity_error)
        self.exceptions += other.exceptions

    def as_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "mean_abs_clean_price_error": self.clean_price_error.mean_abs,
            "max_abs_clean_price_error": self.clean_price_error.max_abs,
            "mean_abs_duration_error": self.duration_error.mean_abs,
            "max_abs_duration_error": self.duration_error.max_abs,
            "mean_abs_dv01_error": self.dv01_error.mean_abs,
            "max_abs_dv01_error": self.dv01_error.max_abs,
            "mean_abs_convexity_error": self.convexity_error.mean_abs,
            "max_abs_convexity_error": self.convexity_error.max_abs,
            "exceptions": self.exceptions,
        }


class WorstTracker:
    def __init__(self, limit: int = 20) -> None:
        self.limit = limit
        self._counter = 0
        self._heap: list[tuple[float, int, dict[str, Any]]] = []

    def add(self, score: float, payload: dict[str, Any]) -> None:
        self._counter += 1
        item = (abs(score), self._counter, payload)
        if len(self._heap) < self.limit:
            heapq.heappush(self._heap, item)
            return
        if item[0] > self._heap[0][0]:
            heapq.heapreplace(self._heap, item)

    def merge(self, rows: list[dict[str, Any]], score_key: str) -> None:
        for row in rows:
            self.add(float(row[score_key]), row)

    def as_sorted_list(self) -> list[dict[str, Any]]:
        return [payload for _, _, payload in sorted(self._heap, key=lambda item: item[0], reverse=True)]


@dataclass
class BacktestAccumulator:
    processed_rows: int = 0
    deduped_rows: int = 0
    duplicate_join_rows_skipped: int = 0
    supported_rows: int = 0
    clean_abs_values: list[float] = field(default_factory=list)
    duration_abs_values: list[float] = field(default_factory=list)
    dv01_abs_values: list[float] = field(default_factory=list)
    convexity_abs_values: list[float] = field(default_factory=list)
    unsupported_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    exception_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    stats_by_rate_type: dict[str, GroupStats] = field(default_factory=lambda: defaultdict(GroupStats))
    stats_by_bond_type: dict[str, GroupStats] = field(default_factory=lambda: defaultdict(GroupStats))
    stats_by_frequency: dict[str, GroupStats] = field(default_factory=lambda: defaultdict(GroupStats))
    worst_clean: WorstTracker = field(default_factory=lambda: WorstTracker(limit=20))
    worst_duration: WorstTracker = field(default_factory=lambda: WorstTracker(limit=20))
    worst_dv01: WorstTracker = field(default_factory=lambda: WorstTracker(limit=20))
    worst_convexity: WorstTracker = field(default_factory=lambda: WorstTracker(limit=20))
    exception_examples: list[dict[str, Any]] = field(default_factory=list)
    unsupported_examples: list[dict[str, Any]] = field(default_factory=list)

    def add_unsupported(self, rate_type: str, bond_type: str, payload: dict[str, Any]) -> None:
        self.unsupported_counts[rate_type] += 1
        self.stats_by_rate_type[rate_type].count += 1
        self.stats_by_bond_type[bond_type].count += 1
        if len(self.unsupported_examples) < 20:
            self.unsupported_examples.append(payload)

    def add_exception(self, rate_type: str, bond_type: str, exc: Exception, payload: dict[str, Any]) -> None:
        message = f"{type(exc).__name__}: {str(exc)}"
        self.exception_counts[message] += 1
        self.stats_by_rate_type[rate_type].exceptions += 1
        self.stats_by_bond_type[bond_type].exceptions += 1
        if len(self.exception_examples) < 20:
            self.exception_examples.append({**payload, "exception": message})

    def add_success(
        self,
        rate_type: str,
        bond_type: str,
        frequency: int,
        clean_diff: float,
        duration_diff: float,
        dv01_diff: float,
        convexity_diff: float,
        payload: dict[str, Any],
    ) -> None:
        self.supported_rows += 1
        self.clean_abs_values.append(abs(clean_diff))
        self.duration_abs_values.append(abs(duration_diff))
        self.dv01_abs_values.append(abs(dv01_diff))
        self.convexity_abs_values.append(abs(convexity_diff))

        self.stats_by_rate_type[rate_type].add(clean_diff, duration_diff, dv01_diff, convexity_diff)
        self.stats_by_bond_type[bond_type].add(clean_diff, duration_diff, dv01_diff, convexity_diff)
        self.stats_by_frequency[str(frequency)].add(clean_diff, duration_diff, dv01_diff, convexity_diff)

        self.worst_clean.add(clean_diff, payload)
        self.worst_duration.add(duration_diff, payload)
        self.worst_dv01.add(dv01_diff, payload)
        self.worst_convexity.add(convexity_diff, payload)

    def merge(self, other: "BacktestAccumulator") -> None:
        self.processed_rows += other.processed_rows
        self.deduped_rows += other.deduped_rows
        self.duplicate_join_rows_skipped += other.duplicate_join_rows_skipped
        self.supported_rows += other.supported_rows
        self.clean_abs_values.extend(other.clean_abs_values)
        self.duration_abs_values.extend(other.duration_abs_values)
        self.dv01_abs_values.extend(other.dv01_abs_values)
        self.convexity_abs_values.extend(other.convexity_abs_values)

        for key, value in other.unsupported_counts.items():
            self.unsupported_counts[key] += value
        for key, value in other.exception_counts.items():
            self.exception_counts[key] += value

        for key, value in other.stats_by_rate_type.items():
            self.stats_by_rate_type[key].merge(value)
        for key, value in other.stats_by_bond_type.items():
            self.stats_by_bond_type[key].merge(value)
        for key, value in other.stats_by_frequency.items():
            self.stats_by_frequency[key].merge(value)

        self.worst_clean.merge(other.worst_clean.as_sorted_list(), "clean_price_diff")
        self.worst_duration.merge(other.worst_duration.as_sorted_list(), "duration_diff")
        self.worst_dv01.merge(other.worst_dv01.as_sorted_list(), "dv01_diff")
        self.worst_convexity.merge(other.worst_convexity.as_sorted_list(), "convexity_diff")

        remaining_exception_slots = max(0, 20 - len(self.exception_examples))
        self.exception_examples.extend(other.exception_examples[:remaining_exception_slots])
        remaining_unsupported_slots = max(0, 20 - len(self.unsupported_examples))
        self.unsupported_examples.extend(other.unsupported_examples[:remaining_unsupported_slots])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backtest bond calculator against ciop references.")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--host", default=os.getenv("BOND_DB_HOST"))
    parser.add_argument("--user", default=os.getenv("BOND_DB_USER"))
    parser.add_argument("--password", default=os.getenv("BOND_DB_PASSWORD"))
    parser.add_argument("--database", default=os.getenv("BOND_DB_NAME", "finance"))
    parser.add_argument("--trade-date")
    parser.add_argument("--start-date")
    parser.add_argument("--end-date")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--output", default="artifacts/backtest_report.json")
    return parser.parse_args()


def make_config(args: argparse.Namespace) -> DatabaseConfig:
    if args.db_config or not (args.host and args.user and args.password):
        return DatabaseConfig.from_env_or_file(args.db_config)
    return DatabaseConfig(host=args.host, user=args.user, password=args.password, database=args.database)


def build_query(filters: dict[str, Any]) -> tuple[str, list[Any]]:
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
        WHERE f.coupon_rate_pct IS NOT NULL
    """
    params: list[Any] = []
    if filters.get("trade_date"):
        sql += " AND f.trade_date = %s"
        params.append(filters["trade_date"])
    elif filters.get("trade_dates"):
        placeholders = ", ".join(["%s"] * len(filters["trade_dates"]))
        sql += f" AND f.trade_date IN ({placeholders})"
        params.extend(filters["trade_dates"])
    if filters.get("start_date"):
        sql += " AND f.trade_date >= %s"
        params.append(filters["start_date"])
    if filters.get("end_date"):
        sql += " AND f.trade_date <= %s"
        params.append(filters["end_date"])
    sql += " ORDER BY f.trade_date, f.windcode"
    if filters.get("limit") is not None:
        sql += " LIMIT %s"
        params.append(filters["limit"])
    return sql, params


def load_trade_dates(config: DatabaseConfig, filters: dict[str, Any]) -> list[str]:
    if filters.get("trade_date"):
        return [filters["trade_date"]]

    sql = """
        SELECT DISTINCT f.trade_date
        FROM ibh_fct_bond_daily_features f
        JOIN ciop c
          ON c.code = f.windcode
         AND c.date = f.trade_date
        WHERE f.coupon_rate_pct IS NOT NULL
    """
    params: list[Any] = []
    if filters.get("start_date"):
        sql += " AND f.trade_date >= %s"
        params.append(filters["start_date"])
    if filters.get("end_date"):
        sql += " AND f.trade_date <= %s"
        params.append(filters["end_date"])
    sql += " ORDER BY f.trade_date"
    if filters.get("limit") is not None:
        raise SystemExit("--limit is only supported in single-worker mode")

    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.Cursor,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return [row[0].isoformat() if isinstance(row[0], date) else str(row[0]) for row in cur.fetchall()]


def evaluate_filters(config: DatabaseConfig, filters: dict[str, Any]) -> BacktestAccumulator:
    repository = BondDataRepository(config)
    repository.preload_explicit_cashflow_schedules()
    pricer = ChinaBondPricer()
    accumulator = BacktestAccumulator()
    primary_issue_cache: dict[str, Any] = {}
    sql, params = build_query(filters)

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
                accumulator.processed_rows += 1
                dedupe_key = (row["windcode"], row["trade_date"])
                if dedupe_key in seen_keys:
                    accumulator.duplicate_join_rows_skipped += 1
                    continue
                seen_keys.add(dedupe_key)
                accumulator.deduped_rows += 1

                raw_rate_type = row["rate_type"] or "UNKNOWN"
                bond_type = row["bond_type_cfets"] or "UNKNOWN"
                base_payload = {
                    "code": row["windcode"],
                    "trade_date": row["trade_date"].isoformat(),
                    "bond_type": bond_type,
                    "rate_type": raw_rate_type,
                    "coupon_rate_pct": float(row["coupon_rate_pct"]),
                }

                if raw_rate_type in {FLOATING_RATE_TYPE, STEPUP_RATE_TYPE}:
                    accumulator.add_unsupported(raw_rate_type, bond_type, base_payload)
                    continue

                feature = FeatureSnapshot(
                    code=row["windcode"],
                    trade_date=row["trade_date"],
                    coupon_rate_pct=float(row["coupon_rate_pct"]),
                    remaining_term_years=float(row["remaining_term_years"]),
                    issue_date=row["issue_date"],
                    bond_short_name=row.get("bond_short_name"),
                    bond_type_cfets=bond_type,
                    rate_type=raw_rate_type,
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
                    maturity_date, original_tenor = repository.infer_maturity_date(feature)
                    if feature.code in primary_issue_cache:
                        primary_issue = primary_issue_cache[feature.code]
                    else:
                        primary_issue = repository.lookup_primary_issue(feature, maturity_date, original_tenor)
                        primary_issue_cache[feature.code] = primary_issue

                    terms, _, _, frequency_fit_error = repository.build_terms_from_snapshots(
                        feature=feature,
                        ciop=ciop,
                        primary_issue=primary_issue,
                        inferred_maturity_date=maturity_date,
                        inferred_original_tenor_years=original_tenor,
                    )
                    settlement_date = feature.trade_date
                    pricing = pricer.price_from_ytm(
                        terms=terms,
                        ytm=ciop.yield_decimal,
                        settlement_date=settlement_date,
                        convention=CFETS_CNBD,
                    )
                except Exception as exc:  # noqa: BLE001
                    accumulator.add_exception(raw_rate_type, bond_type, exc, base_payload)
                    continue

                clean_diff = pricing.clean_price - ciop.net_price
                duration_diff = pricing.modified_duration - ciop.modified_duration
                dv01_diff = pricing.dv01 - ciop.vobp
                convexity_diff = pricing.convexity - ciop.convexity

                payload = {
                    **base_payload,
                    "resolved_rate_type": terms.rate_type.value,
                    "inferred_frequency": terms.coupon_frequency,
                    "settlement_date": settlement_date.isoformat(),
                    "clean_price_diff": clean_diff,
                    "duration_diff": duration_diff,
                    "dv01_diff": dv01_diff,
                    "convexity_diff": convexity_diff,
                    "ciop_net_price": ciop.net_price,
                    "calc_clean_price": pricing.clean_price,
                    "ciop_duration": ciop.modified_duration,
                    "calc_duration": pricing.modified_duration,
                    "ciop_vobp": ciop.vobp,
                    "calc_dv01": pricing.dv01,
                    "frequency_fit_error": frequency_fit_error,
                    "explicit_cashflow_count": len(terms.explicit_cashflows),
                }
                accumulator.add_success(
                    rate_type=terms.rate_type.value,
                    bond_type=bond_type,
                    frequency=terms.coupon_frequency,
                    clean_diff=clean_diff,
                    duration_diff=duration_diff,
                    dv01_diff=dv01_diff,
                    convexity_diff=convexity_diff,
                    payload=payload,
                )
    return accumulator


def worker_run(config_dict: dict[str, Any], filters: dict[str, Any]) -> BacktestAccumulator:
    config = DatabaseConfig(**config_dict)
    return evaluate_filters(config, filters)


def chunk_trade_dates(trade_dates: list[str], workers: int) -> list[list[str]]:
    if not trade_dates:
        return []
    chunk_count = min(max(workers, 1), len(trade_dates))
    chunks: list[list[str]] = [[] for _ in range(chunk_count)]
    for index, trade_date in enumerate(trade_dates):
        chunks[index % chunk_count].append(trade_date)
    return [chunk for chunk in chunks if chunk]


def summarize_values(values: list[float]) -> dict[str, float]:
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


def build_report(filters: dict[str, Any], accumulator: BacktestAccumulator, elapsed: float) -> dict[str, Any]:
    exception_rows = sum(accumulator.exception_counts.values())
    unsupported_rows = accumulator.deduped_rows - accumulator.supported_rows - exception_rows
    return {
        "filters": filters,
        "summary": {
            "processed_rows": accumulator.processed_rows,
            "deduped_rows": accumulator.deduped_rows,
            "duplicate_join_rows_skipped": accumulator.duplicate_join_rows_skipped,
            "supported_rows": accumulator.supported_rows,
            "unsupported_rows": unsupported_rows,
            "exception_rows": exception_rows,
            "elapsed_seconds": elapsed,
        },
        "global_error_stats": {
            "clean_price": summarize_values(accumulator.clean_abs_values),
            "duration": summarize_values(accumulator.duration_abs_values),
            "dv01": summarize_values(accumulator.dv01_abs_values),
            "convexity": summarize_values(accumulator.convexity_abs_values),
        },
        "unsupported_counts": dict(sorted(accumulator.unsupported_counts.items(), key=lambda item: item[1], reverse=True)),
        "exception_counts": dict(sorted(accumulator.exception_counts.items(), key=lambda item: item[1], reverse=True)),
        "stats_by_rate_type": {key: value.as_dict() for key, value in sorted(accumulator.stats_by_rate_type.items())},
        "stats_by_bond_type": {key: value.as_dict() for key, value in sorted(accumulator.stats_by_bond_type.items())},
        "stats_by_inferred_frequency": {key: value.as_dict() for key, value in sorted(accumulator.stats_by_frequency.items())},
        "worst_examples": {
            "clean_price": accumulator.worst_clean.as_sorted_list(),
            "duration": accumulator.worst_duration.as_sorted_list(),
            "dv01": accumulator.worst_dv01.as_sorted_list(),
            "convexity": accumulator.worst_convexity.as_sorted_list(),
        },
        "unsupported_examples": accumulator.unsupported_examples,
        "exception_examples": accumulator.exception_examples,
    }


def run_parallel(config: DatabaseConfig, filters: dict[str, Any], workers: int) -> BacktestAccumulator:
    trade_dates = load_trade_dates(config, filters)
    trade_date_chunks = chunk_trade_dates(trade_dates, workers)
    accumulator = BacktestAccumulator()
    config_dict = {
        "host": config.host,
        "user": config.user,
        "password": config.password,
        "database": config.database,
        "charset": config.charset,
    }

    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as executor:
        futures = [
            executor.submit(
                worker_run,
                config_dict,
                {
                    "trade_date": None,
                    "trade_dates": trade_date_chunk,
                    "start_date": None,
                    "end_date": None,
                    "limit": None,
                },
            )
            for trade_date_chunk in trade_date_chunks
        ]
        for index, future in enumerate(concurrent.futures.as_completed(futures), start=1):
            accumulator.merge(future.result())
            print(f"completed_chunks={index}/{len(futures)}")
    return accumulator


def main() -> None:
    args = parse_args()
    config = make_config(args)
    filters = {
        "trade_date": args.trade_date,
        "start_date": args.start_date,
        "end_date": args.end_date,
        "limit": args.limit,
    }

    start_time = time.perf_counter()
    if args.workers > 1 and args.trade_date is None and args.limit is None:
        accumulator = run_parallel(config, filters, workers=args.workers)
    else:
        accumulator = evaluate_filters(config, filters)
    elapsed = time.perf_counter() - start_time

    report = build_report(filters, accumulator, elapsed)
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    print(f"report_written_to={output_path}")


if __name__ == "__main__":
    main()
