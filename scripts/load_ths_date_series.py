from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pymysql

from china_bond_calculator.data import DatabaseConfig
from china_bond_calculator.ths_date_series import (
    build_points_from_payload,
    build_requests_session,
    fetch_formula_payload,
    load_cookies_from_playwright_session,
    point_to_row,
)


VALID_TABLE_NAME = re.compile(r"^[A-Za-z0-9_]+$")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Load THS DateSeries formula results into MySQL.")
    parser.add_argument("--formula", action="append", required=True, help="Repeatable THS formula to fetch")
    parser.add_argument("--playwright-session", default="thslogin", help="Named playwright-cli session to reuse")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--host", default=os.getenv("BOND_DB_HOST"))
    parser.add_argument("--user", default=os.getenv("BOND_DB_USER"))
    parser.add_argument("--password", default=os.getenv("BOND_DB_PASSWORD"))
    parser.add_argument("--database", default=os.getenv("BOND_DB_NAME", "finance"))
    parser.add_argument("--table", default="ths_date_series_values")
    parser.add_argument("--timeout-seconds", type=float, default=30.0)
    parser.add_argument(
        "--report-path",
        type=Path,
        default=Path("artifacts") / "ths_date_series_load_report.json",
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def make_config(args: argparse.Namespace) -> DatabaseConfig:
    if args.db_config or not (args.host and args.user and args.password):
        return DatabaseConfig.from_env_or_file(args.db_config)
    return DatabaseConfig(host=args.host, user=args.user, password=args.password, database=args.database)


def validate_table_name(table_name: str) -> str:
    if not VALID_TABLE_NAME.fullmatch(table_name):
        raise ValueError(f"Unsafe table name: {table_name}")
    return table_name


def create_table(conn: pymysql.connections.Connection, table_name: str) -> None:
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{table_name}` (
        formula_hash CHAR(64) NOT NULL,
        formula TEXT NOT NULL,
        thscode VARCHAR(128) NOT NULL,
        obs_time VARCHAR(64) NOT NULL,
        item_id VARCHAR(128) NOT NULL,
        item_cnname VARCHAR(255) NULL,
        item_enname VARCHAR(255) NULL,
        data_type VARCHAR(64) NULL,
        value_num DECIMAL(30,12) NULL,
        value_text TEXT NULL,
        raw_value LONGTEXT NULL,
        source VARCHAR(32) NOT NULL DEFAULT 'THS_DS',
        fetched_at DATETIME NOT NULL,
        PRIMARY KEY (formula_hash, thscode, obs_time, item_id),
        KEY idx_item_time (item_id, obs_time),
        KEY idx_thscode_item_time (thscode, item_id, obs_time)
    ) CHARACTER SET utf8mb4
    """
    with conn.cursor() as cur:
        cur.execute(sql)


def upsert_rows(conn: pymysql.connections.Connection, table_name: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    sql = f"""
    INSERT INTO `{table_name}` (
        formula_hash,
        formula,
        thscode,
        obs_time,
        item_id,
        item_cnname,
        item_enname,
        data_type,
        value_num,
        value_text,
        raw_value,
        source,
        fetched_at
    ) VALUES (
        %(formula_hash)s,
        %(formula)s,
        %(thscode)s,
        %(obs_time)s,
        %(item_id)s,
        %(item_cnname)s,
        %(item_enname)s,
        %(data_type)s,
        %(value_num)s,
        %(value_text)s,
        %(raw_value)s,
        %(source)s,
        %(fetched_at)s
    )
    ON DUPLICATE KEY UPDATE
        formula = VALUES(formula),
        item_cnname = VALUES(item_cnname),
        item_enname = VALUES(item_enname),
        data_type = VALUES(data_type),
        value_num = VALUES(value_num),
        value_text = VALUES(value_text),
        raw_value = VALUES(raw_value),
        source = VALUES(source),
        fetched_at = VALUES(fetched_at)
    """
    with conn.cursor() as cur:
        cur.executemany(sql, rows)


def main() -> None:
    args = parse_args()
    table_name = validate_table_name(args.table)
    config = make_config(args)

    cookies = load_cookies_from_playwright_session(args.playwright_session)
    http_session = build_requests_session(cookies)

    fetched_at = datetime.now()
    rows: list[dict[str, Any]] = []
    per_formula_counts: dict[str, int] = {}

    for formula in args.formula:
        payload = fetch_formula_payload(http_session, formula=formula, timeout_seconds=args.timeout_seconds)
        points = build_points_from_payload(formula=formula, payload=payload, fetched_at=fetched_at)
        per_formula_counts[formula] = len(points)
        rows.extend(point_to_row(point) for point in points)

    report = {
        "table": table_name,
        "formula_count": len(args.formula),
        "row_count": len(rows),
        "playwright_session": args.playwright_session,
        "fetched_at": fetched_at.isoformat(timespec="seconds"),
        "per_formula_counts": per_formula_counts,
        "dry_run": bool(args.dry_run),
    }

    if not args.dry_run:
        with pymysql.connect(
            host=config.host,
            user=config.user,
            password=config.password,
            database=config.database,
            charset=config.charset,
            autocommit=False,
        ) as conn:
            create_table(conn, table_name)
            upsert_rows(conn, table_name, rows)
            conn.commit()

    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    args.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
