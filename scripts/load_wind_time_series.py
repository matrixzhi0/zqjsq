from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pymysql
from WindPy import w

from china_bond_calculator.data import DatabaseConfig
from china_bond_calculator.wind_time_series import (
    flatten_wind_response,
    infer_wind_series_metadata,
    metadata_to_row,
    point_to_row,
)


VALID_TABLE_NAME = re.compile(r"^[A-Za-z0-9_]+$")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Load Wind EDB/WSD time series into MySQL.")
    parser.add_argument("--mode", choices=["edb", "wsd"], required=True)
    parser.add_argument("--codes", help="Comma-separated Wind codes")
    parser.add_argument("--code", action="append", help="Repeatable Wind code")
    parser.add_argument("--fields", default="close", help="Comma-separated field names for WSD")
    parser.add_argument("--start-date", required=True)
    parser.add_argument("--end-date", required=True)
    parser.add_argument("--options", default="")
    parser.add_argument("--table", default="wind_time_series_values")
    parser.add_argument("--metadata-table", default="wind_time_series_catalog")
    parser.add_argument("--source-label")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--host", default=os.getenv("BOND_DB_HOST"))
    parser.add_argument("--user", default=os.getenv("BOND_DB_USER"))
    parser.add_argument("--password", default=os.getenv("BOND_DB_PASSWORD"))
    parser.add_argument("--database", default=os.getenv("BOND_DB_NAME", "finance"))
    parser.add_argument(
        "--report-path",
        type=Path,
        default=Path("artifacts") / "wind_time_series_load_report.json",
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def parse_codes(args: argparse.Namespace) -> list[str]:
    codes: list[str] = []
    if args.codes:
        codes.extend(code.strip() for code in args.codes.split(",") if code.strip())
    if args.code:
        codes.extend(code.strip() for code in args.code if code and code.strip())
    deduped: list[str] = []
    seen: set[str] = set()
    for code in codes:
        if code not in seen:
            seen.add(code)
            deduped.append(code)
    if not deduped:
        raise SystemExit("At least one Wind code is required via --codes or --code")
    return deduped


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
        source VARCHAR(32) NOT NULL,
        mode VARCHAR(8) NOT NULL,
        wind_code VARCHAR(64) NOT NULL,
        field_name VARCHAR(64) NOT NULL,
        obs_time DATE NOT NULL,
        value_num DECIMAL(30,12) NULL,
        value_text TEXT NULL,
        fetched_at DATETIME NOT NULL,
        PRIMARY KEY (source, wind_code, field_name, obs_time),
        KEY idx_code_field_time (wind_code, field_name, obs_time)
    ) CHARACTER SET utf8mb4
    """
    with conn.cursor() as cur:
        cur.execute(sql)


def create_metadata_table(conn: pymysql.connections.Connection, table_name: str) -> None:
    sql = f"""
    CREATE TABLE IF NOT EXISTS `{table_name}` (
        source VARCHAR(32) NOT NULL,
        mode VARCHAR(8) NOT NULL,
        wind_code VARCHAR(64) NOT NULL,
        curve_family VARCHAR(32) NULL,
        curve_kind VARCHAR(32) NULL,
        issuer_bucket VARCHAR(32) NULL,
        tenor_label VARCHAR(16) NULL,
        tenor_years DECIMAL(18,12) NULL,
        display_name VARCHAR(128) NULL,
        metadata_source VARCHAR(32) NOT NULL,
        updated_at DATETIME NOT NULL,
        PRIMARY KEY (source, wind_code),
        KEY idx_family_kind_tenor (curve_family, curve_kind, tenor_years)
    ) CHARACTER SET utf8mb4
    """
    with conn.cursor() as cur:
        cur.execute(sql)


def upsert_rows(conn: pymysql.connections.Connection, table_name: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    sql = f"""
    INSERT INTO `{table_name}` (
        source,
        mode,
        wind_code,
        field_name,
        obs_time,
        value_num,
        value_text,
        fetched_at
    ) VALUES (
        %(source)s,
        %(mode)s,
        %(wind_code)s,
        %(field_name)s,
        %(obs_time)s,
        %(value_num)s,
        %(value_text)s,
        %(fetched_at)s
    )
    ON DUPLICATE KEY UPDATE
        mode = VALUES(mode),
        value_num = VALUES(value_num),
        value_text = VALUES(value_text),
        fetched_at = VALUES(fetched_at)
    """
    with conn.cursor() as cur:
        cur.executemany(sql, rows)


def upsert_metadata_rows(conn: pymysql.connections.Connection, table_name: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    sql = f"""
    INSERT INTO `{table_name}` (
        source,
        mode,
        wind_code,
        curve_family,
        curve_kind,
        issuer_bucket,
        tenor_label,
        tenor_years,
        display_name,
        metadata_source,
        updated_at
    ) VALUES (
        %(source)s,
        %(mode)s,
        %(wind_code)s,
        %(curve_family)s,
        %(curve_kind)s,
        %(issuer_bucket)s,
        %(tenor_label)s,
        %(tenor_years)s,
        %(display_name)s,
        %(metadata_source)s,
        %(updated_at)s
    )
    ON DUPLICATE KEY UPDATE
        mode = VALUES(mode),
        curve_family = VALUES(curve_family),
        curve_kind = VALUES(curve_kind),
        issuer_bucket = VALUES(issuer_bucket),
        tenor_label = VALUES(tenor_label),
        tenor_years = VALUES(tenor_years),
        display_name = VALUES(display_name),
        metadata_source = VALUES(metadata_source),
        updated_at = VALUES(updated_at)
    """
    with conn.cursor() as cur:
        cur.executemany(sql, rows)


def fetch_code_rows(
    *,
    mode: str,
    wind_code: str,
    field_names: list[str],
    start_date: str,
    end_date: str,
    options: str,
    fetched_at: datetime,
    source_label: str,
) -> list[dict[str, Any]]:
    if mode == "edb":
        response = w.edb(wind_code, start_date, end_date, options)
    else:
        response = w.wsd(wind_code, ",".join(field_names), start_date, end_date, options)
    if response.ErrorCode != 0:
        raise RuntimeError(f"Wind {mode} request failed for {wind_code}: {response.ErrorCode}")

    response_fields = [str(field) for field in response.Fields]
    response_times = list(response.Times)
    response_data = [list(series) for series in response.Data]
    points = flatten_wind_response(
        source=source_label,
        mode=mode,
        wind_code=wind_code,
        fields=response_fields,
        times=response_times,
        data=response_data,
        fetched_at=fetched_at,
    )
    return [point_to_row(point) for point in points]


def main() -> None:
    args = parse_args()
    codes = parse_codes(args)
    table_name = validate_table_name(args.table)
    metadata_table_name = validate_table_name(args.metadata_table)
    config = make_config(args)
    field_names = [field.strip() for field in args.fields.split(",") if field.strip()]
    source_label = args.source_label or ("WindEDB" if args.mode == "edb" else "WindWSD")

    start_result = w.start()
    if start_result.ErrorCode != 0 or not w.isconnected():
        raise RuntimeError(f"Failed to connect WindPy: {start_result}")

    fetched_at = datetime.now()
    rows: list[dict[str, Any]] = []
    metadata_rows: list[dict[str, Any]] = []
    per_code_counts: dict[str, int] = {}
    for wind_code in codes:
        code_rows = fetch_code_rows(
            mode=args.mode,
            wind_code=wind_code,
            field_names=field_names,
            start_date=args.start_date,
            end_date=args.end_date,
            options=args.options,
            fetched_at=fetched_at,
            source_label=source_label,
        )
        per_code_counts[wind_code] = len(code_rows)
        rows.extend(code_rows)
        metadata = infer_wind_series_metadata(
            source=source_label,
            mode=args.mode,
            wind_code=wind_code,
            updated_at=fetched_at,
        )
        metadata_rows.append(metadata_to_row(metadata))

    report = {
        "mode": args.mode,
        "table": table_name,
        "source_label": source_label,
        "code_count": len(codes),
        "row_count": len(rows),
        "metadata_row_count": len(metadata_rows),
        "fields": field_names,
        "start_date": args.start_date,
        "end_date": args.end_date,
        "options": args.options,
        "fetched_at": fetched_at.isoformat(timespec="seconds"),
        "per_code_counts": per_code_counts,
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
            create_metadata_table(conn, metadata_table_name)
            upsert_rows(conn, table_name, rows)
            upsert_metadata_rows(conn, metadata_table_name, metadata_rows)
            conn.commit()

    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    args.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
