from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pymysql
from WindPy import w

from china_bond_calculator.data import DatabaseConfig
from china_bond_calculator.wind_frn import (
    FRN_TERM_FIELDS,
    WindFRNCashflow,
    WindFRNTerm,
    frn_cashflow_to_row,
    frn_term_to_row,
    parse_wset_cashflows,
    parse_wss_terms,
)


FLOATING_RATE_HEX = "E6B5AEE58AA8E588A9E78E87"

CREATE_TERMS_SQL = """
CREATE TABLE IF NOT EXISTS wind_frn_terms (
    wind_code VARCHAR(32) NOT NULL PRIMARY KEY,
    base_rate VARCHAR(255) NULL,
    spread_pct DECIMAL(20,8) NULL,
    base_rate_description TEXT NULL,
    issue_first_price_date DATE NULL,
    coupon_rate_pct DECIMAL(20,8) NULL,
    base_rate_level_pct DECIMAL(20,8) NULL,
    spread_level_pct DECIMAL(20,8) NULL,
    interest_floor_pct DECIMAL(20,8) NULL,
    fetched_at DATETIME NOT NULL
) CHARACTER SET utf8mb4
"""

UPSERT_TERMS_SQL = """
INSERT INTO wind_frn_terms (
    wind_code,
    base_rate,
    spread_pct,
    base_rate_description,
    issue_first_price_date,
    coupon_rate_pct,
    base_rate_level_pct,
    spread_level_pct,
    interest_floor_pct,
    fetched_at
) VALUES (
    %(wind_code)s,
    %(base_rate)s,
    %(spread_pct)s,
    %(base_rate_description)s,
    %(issue_first_price_date)s,
    %(coupon_rate_pct)s,
    %(base_rate_level_pct)s,
    %(spread_level_pct)s,
    %(interest_floor_pct)s,
    %(fetched_at)s
)
ON DUPLICATE KEY UPDATE
    base_rate = VALUES(base_rate),
    spread_pct = VALUES(spread_pct),
    base_rate_description = VALUES(base_rate_description),
    issue_first_price_date = VALUES(issue_first_price_date),
    coupon_rate_pct = VALUES(coupon_rate_pct),
    base_rate_level_pct = VALUES(base_rate_level_pct),
    spread_level_pct = VALUES(spread_level_pct),
    interest_floor_pct = VALUES(interest_floor_pct),
    fetched_at = VALUES(fetched_at)
"""

CREATE_CASHFLOW_SQL = """
CREATE TABLE IF NOT EXISTS wind_frn_cashflow (
    wind_code VARCHAR(32) NOT NULL,
    cash_flows_date DATE NOT NULL,
    accrued_interest_per_100 DECIMAL(20,8) NULL,
    accrued_principal_per_100 DECIMAL(20,8) NULL,
    cash_flows_per_100 DECIMAL(20,8) NULL,
    cf_type VARCHAR(64) NOT NULL DEFAULT '',
    coupon_rate_pct DECIMAL(20,8) NULL,
    fetched_at DATETIME NOT NULL,
    PRIMARY KEY (wind_code, cash_flows_date, cf_type)
) CHARACTER SET utf8mb4
"""

UPSERT_CASHFLOW_SQL = """
INSERT INTO wind_frn_cashflow (
    wind_code,
    cash_flows_date,
    accrued_interest_per_100,
    accrued_principal_per_100,
    cash_flows_per_100,
    cf_type,
    coupon_rate_pct,
    fetched_at
) VALUES (
    %(wind_code)s,
    %(cash_flows_date)s,
    %(accrued_interest_per_100)s,
    %(accrued_principal_per_100)s,
    %(cash_flows_per_100)s,
    %(cf_type)s,
    %(coupon_rate_pct)s,
    %(fetched_at)s
)
ON DUPLICATE KEY UPDATE
    accrued_interest_per_100 = VALUES(accrued_interest_per_100),
    accrued_principal_per_100 = VALUES(accrued_principal_per_100),
    cash_flows_per_100 = VALUES(cash_flows_per_100),
    coupon_rate_pct = VALUES(coupon_rate_pct),
    fetched_at = VALUES(fetched_at)
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Load FRN term sheets and cashflows from Wind into SQL.")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--codes", help="Comma-separated Wind codes. Defaults to floating-rate codes discovered from SQL.")
    parser.add_argument("--limit", type=int, help="Optional limit applied after SQL code discovery")
    parser.add_argument(
        "--report-path",
        type=Path,
        default=Path("artifacts") / "wind_frn_load_report.json",
    )
    return parser.parse_args()


def connect(config: DatabaseConfig) -> pymysql.connections.Connection:
    return pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
    )


def ensure_tables(conn: pymysql.connections.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(CREATE_TERMS_SQL)
        cur.execute(CREATE_CASHFLOW_SQL)
    conn.commit()


def load_codes(conn: pymysql.connections.Connection, *, explicit_codes: str | None, limit: int | None) -> list[str]:
    if explicit_codes:
        codes = [item.strip() for item in explicit_codes.split(",") if item.strip()]
        return sorted(set(codes))
    sql = """
        SELECT DISTINCT windcode
        FROM ibh_fct_bond_daily_features
        WHERE HEX(rate_type) = %s
        ORDER BY windcode
    """
    params: list[Any] = [FLOATING_RATE_HEX]
    if limit is not None:
        sql += " LIMIT %s"
        params.append(limit)
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return [row["windcode"] for row in cur.fetchall()]


def fetch_terms(wind_codes: list[str]) -> list[WindFRNTerm]:
    if not wind_codes:
        return []
    result = w.wss(",".join(wind_codes), ",".join(FRN_TERM_FIELDS))
    if result.ErrorCode != 0:
        raise RuntimeError(f"Wind WSS failed with error {result.ErrorCode}")
    return parse_wss_terms(
        wind_codes=wind_codes,
        fields=list(result.Fields),
        data=result.Data,
        fetched_at=datetime.now(),
    )


def fetch_cashflows(wind_code: str) -> list[WindFRNCashflow]:
    result = w.wset("cashflow", f"windcode={wind_code}")
    if result.ErrorCode != 0:
        raise RuntimeError(f"Wind WSET cashflow failed for {wind_code} with error {result.ErrorCode}")
    return parse_wset_cashflows(
        wind_code=wind_code,
        fields=list(result.Fields),
        data=result.Data,
        fetched_at=datetime.now(),
    )


def upsert_terms(conn: pymysql.connections.Connection, terms: list[WindFRNTerm]) -> int:
    if not terms:
        return 0
    with conn.cursor() as cur:
        cur.executemany(UPSERT_TERMS_SQL, [frn_term_to_row(item) for item in terms])
    conn.commit()
    return len(terms)


def upsert_cashflows(conn: pymysql.connections.Connection, cashflows: list[WindFRNCashflow]) -> int:
    if not cashflows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(UPSERT_CASHFLOW_SQL, [frn_cashflow_to_row(item) for item in cashflows])
    conn.commit()
    return len(cashflows)


def main() -> None:
    args = parse_args()
    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    config = DatabaseConfig.from_env_or_file(args.db_config)
    status = w.start()
    if getattr(status, "ErrorCode", -1) != 0:
        raise RuntimeError(f"Failed to start WindPy session: {getattr(status, 'ErrorCode', None)}")

    report: dict[str, Any] = {
        "started_at": datetime.now().isoformat(),
        "codes": [],
        "term_rows": 0,
        "cashflow_rows": 0,
        "cashflow_code_count": 0,
        "errors": [],
    }

    with connect(config) as conn:
        ensure_tables(conn)
        codes = load_codes(conn, explicit_codes=args.codes, limit=args.limit)
        report["codes"] = codes
        terms = fetch_terms(codes)
        report["term_rows"] = upsert_terms(conn, terms)

        for wind_code in codes:
            try:
                cashflows = fetch_cashflows(wind_code)
                report["cashflow_rows"] += upsert_cashflows(conn, cashflows)
                report["cashflow_code_count"] += 1
                print(f"loaded {wind_code} cashflows={len(cashflows)}")
            except Exception as exc:  # noqa: BLE001
                report["errors"].append({"wind_code": wind_code, "error": repr(exc)})
                print(f"error {wind_code}: {exc}")

    report["finished_at"] = datetime.now().isoformat()
    report["error_count"] = len(report["errors"])
    args.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
