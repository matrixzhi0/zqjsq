from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import pymysql

from ..data import DatabaseConfig
from ..pricer import ChinaBondPricer
from .calculator_adapter import build_code_reference_dates, calculate_ytm_diagnostics, load_terms_map_for_code_dates
from .curve_repository import WindCurveRepository


@dataclass(frozen=True)
class BucketRule:
    name: str
    labels: tuple[str, ...]
    benchmark_source: str
    benchmark_curve_kind: str
    benchmark_proxy: str
    text_contains_any: tuple[str, ...] = ()
    uses_benchmark_proxy: bool = False


@dataclass(frozen=True)
class FixedFairValueRecord:
    trade_date: date
    code: str
    bond_short_name: str | None
    issuer_name: str | None
    basic_info_source: str
    issuer_bucket: str
    bond_type_cfets: str | None
    benchmark_source: str
    benchmark_curve_kind: str
    benchmark_curve_date: date
    benchmark_proxy: str
    uses_benchmark_proxy: bool
    curve_date_lag_days: int
    remaining_term_years: float
    observed_yield_pct: float
    benchmark_yield_pct: float
    yield_spread_bp: float
    net_price: float
    modified_duration: float | None
    dv01: float | None
    calc_terms_source: str | None
    calc_clean_price: float | None
    calc_dirty_price: float | None
    calc_accrued_interest: float | None
    calc_modified_duration: float | None
    calc_dv01: float | None
    calc_convexity: float | None
    ciop_clean_gap: float | None
    ciop_duration_gap: float | None
    ciop_dv01_gap: float | None
    tenor_clamped: bool

    def to_row(self) -> dict[str, Any]:
        return {
            "trade_date": self.trade_date.isoformat(),
            "code": self.code,
            "bond_short_name": self.bond_short_name,
            "issuer_name": self.issuer_name,
            "basic_info_source": self.basic_info_source,
            "issuer_bucket": self.issuer_bucket,
            "bond_type_cfets": self.bond_type_cfets,
            "benchmark_source": self.benchmark_source,
            "benchmark_curve_kind": self.benchmark_curve_kind,
            "benchmark_curve_date": self.benchmark_curve_date.isoformat(),
            "benchmark_proxy": self.benchmark_proxy,
            "uses_benchmark_proxy": self.uses_benchmark_proxy,
            "curve_date_lag_days": self.curve_date_lag_days,
            "remaining_term_years": round(self.remaining_term_years, 8),
            "observed_yield_pct": round(self.observed_yield_pct, 8),
            "benchmark_yield_pct": round(self.benchmark_yield_pct, 8),
            "yield_spread_bp": round(self.yield_spread_bp, 8),
            "net_price": round(self.net_price, 8),
            "modified_duration": None if self.modified_duration is None else round(self.modified_duration, 8),
            "dv01": None if self.dv01 is None else round(self.dv01, 8),
            "calc_terms_source": self.calc_terms_source,
            "calc_clean_price": None if self.calc_clean_price is None else round(self.calc_clean_price, 8),
            "calc_dirty_price": None if self.calc_dirty_price is None else round(self.calc_dirty_price, 8),
            "calc_accrued_interest": None
            if self.calc_accrued_interest is None
            else round(self.calc_accrued_interest, 8),
            "calc_modified_duration": None
            if self.calc_modified_duration is None
            else round(self.calc_modified_duration, 8),
            "calc_dv01": None if self.calc_dv01 is None else round(self.calc_dv01, 8),
            "calc_convexity": None if self.calc_convexity is None else round(self.calc_convexity, 8),
            "ciop_clean_gap": None if self.ciop_clean_gap is None else round(self.ciop_clean_gap, 8),
            "ciop_duration_gap": None if self.ciop_duration_gap is None else round(self.ciop_duration_gap, 8),
            "ciop_dv01_gap": None if self.ciop_dv01_gap is None else round(self.ciop_dv01_gap, 8),
            "tenor_clamped": self.tenor_clamped,
        }


def build_bucket_rules(config: dict[str, Any]) -> list[BucketRule]:
    research = config.get("fixed_income_research", {})
    buckets = research.get("asset_buckets", {})
    rules: list[BucketRule] = []
    for name, payload in buckets.items():
        benchmark_proxy = str(payload["benchmark_proxy"])
        rules.append(
            BucketRule(
                name=name,
                labels=tuple(str(item) for item in payload.get("labels", [])),
                benchmark_source=str(payload["benchmark_source"]),
                benchmark_curve_kind=str(payload.get("benchmark_curve_kind", "ytm")),
                benchmark_proxy=benchmark_proxy,
                text_contains_any=tuple(str(item) for item in payload.get("text_contains_any", [])),
                uses_benchmark_proxy="proxy" in benchmark_proxy,
            )
        )
    return rules


def classify_bucket(row: dict[str, Any], rules: list[BucketRule]) -> BucketRule | None:
    bond_type = str(row.get("bond_type_cfets") or "").strip()
    text_blob = " ".join(
        [
            str(row.get("bond_short_name") or ""),
            str(row.get("issuer_name") or ""),
            str(row.get("code") or row.get("windcode") or ""),
        ]
    )
    for rule in rules:
        if rule.labels and bond_type not in rule.labels:
            continue
        if rule.text_contains_any and not any(token in text_blob for token in rule.text_contains_any):
            continue
        return rule
    return None


def build_fixed_fair_value_panel(
    *,
    config: DatabaseConfig,
    universe_config: dict[str, Any],
    start_date: date,
    end_date: date,
    limit: int | None = None,
) -> list[FixedFairValueRecord]:
    rules = build_bucket_rules(universe_config)
    sources = sorted({rule.benchmark_source for rule in rules})
    curve_store = WindCurveRepository(config).load_curve_store(sources=sources, start_date=start_date, end_date=end_date)
    rows = fetch_candidate_rows(config=config, start_date=start_date, end_date=end_date, limit=limit)
    reference_dates = build_code_reference_dates((str(row["code"]), row["trade_date"]) for row in rows)
    terms_map = load_terms_map_for_code_dates(config=config, code_trade_dates=reference_dates)
    pricer = ChinaBondPricer()
    records: list[FixedFairValueRecord] = []

    for row in rows:
        rule = classify_bucket(row, rules)
        if rule is None:
            continue

        snapshot = curve_store.resolve_snapshot(rule.benchmark_source, row["trade_date"])
        if snapshot is None:
            continue

        benchmark_yield_pct, tenor_clamped = snapshot.interpolate_value_pct(float(row["remaining_term_years"]))
        observed_yield_pct = float(row["yield_pct"])
        diagnostics = None
        terms = terms_map.get(str(row["code"]))
        if terms is not None:
            try:
                diagnostics = calculate_ytm_diagnostics(
                    terms=terms,
                    settlement_date=row["trade_date"],
                    yield_pct=observed_yield_pct,
                    pricer=pricer,
                )
            except (RuntimeError, ValueError):
                diagnostics = None
        records.append(
            FixedFairValueRecord(
                trade_date=row["trade_date"],
                code=row["code"],
                bond_short_name=row.get("bond_short_name"),
                issuer_name=row.get("issuer_name"),
                basic_info_source=str(row.get("basic_info_source") or "features"),
                issuer_bucket=rule.name,
                bond_type_cfets=row.get("bond_type_cfets"),
                benchmark_source=rule.benchmark_source,
                benchmark_curve_kind=rule.benchmark_curve_kind,
                benchmark_curve_date=snapshot.curve_date,
                benchmark_proxy=rule.benchmark_proxy,
                uses_benchmark_proxy=rule.uses_benchmark_proxy,
                curve_date_lag_days=(row["trade_date"] - snapshot.curve_date).days,
                remaining_term_years=float(row["remaining_term_years"]),
                observed_yield_pct=observed_yield_pct,
                benchmark_yield_pct=benchmark_yield_pct,
                yield_spread_bp=(observed_yield_pct - benchmark_yield_pct) * 100.0,
                net_price=float(row["net_price"]),
                modified_duration=None if row.get("modified_duration") is None else float(row["modified_duration"]),
                dv01=None if row.get("dv01") is None else float(row["dv01"]),
                calc_terms_source=None if terms is None else terms.source_table,
                calc_clean_price=None if diagnostics is None else diagnostics.clean_price,
                calc_dirty_price=None if diagnostics is None else diagnostics.dirty_price,
                calc_accrued_interest=None if diagnostics is None else diagnostics.accrued_interest,
                calc_modified_duration=None if diagnostics is None else diagnostics.modified_duration,
                calc_dv01=None if diagnostics is None else diagnostics.dv01,
                calc_convexity=None if diagnostics is None else diagnostics.convexity,
                ciop_clean_gap=None if diagnostics is None else float(row["net_price"]) - diagnostics.clean_price,
                ciop_duration_gap=None
                if diagnostics is None or row.get("modified_duration") is None
                else float(row["modified_duration"]) - diagnostics.modified_duration,
                ciop_dv01_gap=None
                if diagnostics is None or row.get("dv01") is None
                else float(row["dv01"]) - diagnostics.dv01,
                tenor_clamped=tenor_clamped,
            )
        )
    return records


def fetch_candidate_rows(
    *,
    config: DatabaseConfig,
    start_date: date,
    end_date: date,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT
            f.windcode AS code,
            f.trade_date,
            COALESCE(g.SEC_NAME, p.bondshortname, f.bond_short_name) AS bond_short_name,
            f.bond_type_cfets,
            COALESCE(p.ratetype, f.rate_type) AS rate_type,
            COALESCE(g.ISSUERUPDATED, p.issuername, f.issuer_name) AS issuer_name,
            COALESCE(g.COUPONRATE, p.weightedrate, p.incomeratio, f.coupon_rate_pct) AS coupon_rate_pct,
            COALESCE(
                GREATEST(DATEDIFF(g.MATURITYDATE, f.trade_date), 0) / 365.2425,
                GREATEST(DATEDIFF(p.duedate, f.trade_date), 0) / 365.2425,
                f.remaining_term_years
            ) AS remaining_term_years,
            COALESCE(g.CARRYDATE, g.ISSUE_FIRSTISSUE, p.intereststartdate, p.issuesartdate, f.issue_date) AS issue_date,
            CASE
                WHEN g.`index` IS NOT NULL THEN 'local_gov_bond_basic_info'
                WHEN p.windcode IS NOT NULL THEN 'wind_bond_issue_primary'
                ELSE 'ibh_fct_bond_daily_features'
            END AS basic_info_source,
            c.YIELD_CNBD AS yield_pct,
            c.NET_CNBD AS net_price,
            c.MODIDURA_CNBD AS modified_duration,
            c.VOBP_CNBD AS dv01
        FROM ibh_fct_bond_daily_features f
        JOIN ciop c
          ON c.code = f.windcode
         AND c.date = f.trade_date
        LEFT JOIN local_gov_bond_basic_info g
          ON g.`index` = f.windcode
        LEFT JOIN wind_bond_issue_primary p
          ON p.windcode = f.windcode
        WHERE f.trade_date BETWEEN %s AND %s
          AND HEX(COALESCE(p.ratetype, f.rate_type)) = 'E59BBAE5AE9AE588A9E78E87'
          AND COALESCE(g.COUPONRATE, p.weightedrate, p.incomeratio, f.coupon_rate_pct) IS NOT NULL
          AND COALESCE(
                GREATEST(DATEDIFF(g.MATURITYDATE, f.trade_date), 0) / 365.2425,
                GREATEST(DATEDIFF(p.duedate, f.trade_date), 0) / 365.2425,
                f.remaining_term_years
              ) IS NOT NULL
          AND c.YIELD_CNBD IS NOT NULL
          AND c.NET_CNBD IS NOT NULL
        ORDER BY f.trade_date, f.windcode
    """
    params: list[Any] = [start_date, end_date]
    if limit is not None:
        sql += " LIMIT %s"
        params.append(limit)

    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())


def summarize_panel(records: list[FixedFairValueRecord]) -> dict[str, Any]:
    by_bucket: dict[str, int] = {}
    calc_enriched_rows = 0
    max_abs_clean_gap = 0.0
    max_abs_duration_gap = 0.0
    max_abs_dv01_gap = 0.0
    for record in records:
        by_bucket[record.issuer_bucket] = by_bucket.get(record.issuer_bucket, 0) + 1
        if record.calc_clean_price is not None:
            calc_enriched_rows += 1
        if record.ciop_clean_gap is not None:
            max_abs_clean_gap = max(max_abs_clean_gap, abs(record.ciop_clean_gap))
        if record.ciop_duration_gap is not None:
            max_abs_duration_gap = max(max_abs_duration_gap, abs(record.ciop_duration_gap))
        if record.ciop_dv01_gap is not None:
            max_abs_dv01_gap = max(max_abs_dv01_gap, abs(record.ciop_dv01_gap))
    return {
        "row_count": len(records),
        "bucket_counts": by_bucket,
        "calc_enriched_rows": calc_enriched_rows,
        "max_abs_clean_gap": max_abs_clean_gap,
        "max_abs_duration_gap": max_abs_duration_gap,
        "max_abs_dv01_gap": max_abs_dv01_gap,
        "min_trade_date": min((record.trade_date for record in records), default=None),
        "max_trade_date": max((record.trade_date for record in records), default=None),
    }
