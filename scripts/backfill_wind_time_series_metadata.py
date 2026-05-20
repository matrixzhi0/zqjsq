from __future__ import annotations

import argparse
import json
import os
import re
from datetime import datetime
from pathlib import Path

import pymysql

from china_bond_calculator.data import DatabaseConfig
from china_bond_calculator.wind_time_series import infer_wind_series_metadata, metadata_to_row


VALID_TABLE_NAME = re.compile(r"^[A-Za-z0-9_]+$")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backfill Wind time-series metadata for already loaded rows.")
    parser.add_argument("--table", default="wind_time_series_values")
    parser.add_argument("--metadata-table", default="wind_time_series_catalog")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--host", default=os.getenv("BOND_DB_HOST"))
    parser.add_argument("--user", default=os.getenv("BOND_DB_USER"))
    parser.add_argument("--password", default=os.getenv("BOND_DB_PASSWORD"))
    parser.add_argument("--database", default=os.getenv("BOND_DB_NAME", "finance"))
    parser.add_argument(
        "--report-path",
        type=Path,
        default=Path("artifacts") / "wind_time_series_metadata_backfill_report.json",
    )
    return parser.parse_args()


def validate_table_name(table_name: str) -> str:
    if not VALID_TABLE_NAME.fullmatch(table_name):
        raise ValueError(f"Unsafe table name: {table_name}")
    return table_name


def make_config(args: argparse.Namespace) -> DatabaseConfig:
    if args.db_config or not (args.host and args.user and args.password):
        return DatabaseConfig.from_env_or_file(args.db_config)
    return DatabaseConfig(host=args.host, user=args.user, password=args.password, database=args.database)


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


def upsert_metadata_rows(conn: pymysql.connections.Connection, table_name: str, rows: list[dict[str, object]]) -> None:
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


def main() -> None:
    args = parse_args()
    table_name = validate_table_name(args.table)
    metadata_table_name = validate_table_name(args.metadata_table)
    config = make_config(args)
    updated_at = datetime.now()

    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        autocommit=False,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        create_metadata_table(conn, metadata_table_name)
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT DISTINCT source, mode, wind_code
                FROM `{table_name}`
                ORDER BY source, wind_code
                """
            )
            series_rows = list(cur.fetchall())

        metadata_rows = [
            metadata_to_row(
                infer_wind_series_metadata(
                    source=row["source"],
                    mode=row["mode"],
                    wind_code=row["wind_code"],
                    updated_at=updated_at,
                )
            )
            for row in series_rows
        ]
        upsert_metadata_rows(conn, metadata_table_name, metadata_rows)
        conn.commit()

    mapped_count = sum(1 for row in metadata_rows if row["tenor_label"] is not None)
    report = {
        "table": table_name,
        "metadata_table": metadata_table_name,
        "series_count": len(series_rows),
        "mapped_count": mapped_count,
        "unmapped_count": len(series_rows) - mapped_count,
        "updated_at": updated_at.isoformat(timespec="seconds"),
    }
    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    args.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
