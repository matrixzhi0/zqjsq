from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

import pymysql

from china_bond_calculator.data import DatabaseConfig


DEFAULT_REPORT_PATH = Path("artifacts") / "wind_local_gov_cashflow_load_report.json"
DEFAULT_JSON_OUTPUT = Path("artifacts") / "missing_wind_local_gov_cashflow_targets.json"
DEFAULT_CSV_OUTPUT = Path("artifacts") / "missing_wind_local_gov_cashflow_targets.csv"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export missing local-government cashflow targets.")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--host")
    parser.add_argument("--user")
    parser.add_argument("--password")
    parser.add_argument("--database", default="finance")
    parser.add_argument("--charset", default="utf8mb4")
    parser.add_argument("--report-path", type=Path, default=DEFAULT_REPORT_PATH)
    parser.add_argument("--json-output", type=Path, default=DEFAULT_JSON_OUTPUT)
    parser.add_argument("--csv-output", type=Path, default=DEFAULT_CSV_OUTPUT)
    return parser.parse_args()


def load_report(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def connect(args: argparse.Namespace) -> pymysql.connections.Connection:
    if args.db_config or not (args.host and args.user and args.password):
        config = DatabaseConfig.from_env_or_file(args.db_config)
    else:
        config = DatabaseConfig(
            host=args.host,
            user=args.user,
            password=args.password,
            database=args.database,
            charset=args.charset,
        )
    return pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    )


def build_missing_error_map(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    missing: dict[str, dict[str, Any]] = {}
    for item in report.get("errors", []):
        code = item["wind_code"]
        missing[code] = {
            "wind_code": code,
            "reported_sec_name": item.get("sec_name"),
            "last_error": item.get("error"),
        }
    for code in report.get("empty_bonds", []):
        missing.setdefault(
            code,
            {
                "wind_code": code,
                "reported_sec_name": None,
                "last_error": "empty_cashflow_payload",
            },
        )
    return missing


def fetch_enriched_rows(
    conn: pymysql.connections.Connection,
    missing_codes: list[str],
) -> dict[str, dict[str, Any]]:
    if not missing_codes:
        return {}

    placeholders = ",".join(["%s"] * len(missing_codes))
    sql = f"""
        SELECT
            f.windcode AS wind_code,
            f.trade_date AS latest_trade_date,
            f.issue_date,
            f.bond_short_name,
            f.bond_type_cfets,
            f.rate_type,
            f.issuer_name,
            f.trade_market,
            f.remaining_term_years,
            b.CARRYDATE AS carry_date,
            b.MATURITYDATE AS maturity_date,
            b.TERM AS term_years,
            b.INTERESTFREQUENCY AS interest_frequency,
            b.REPAYMENTMETHOD AS repayment_method,
            b.CLAUSE AS clause,
            b.CLAUSEITEM AS clause_item,
            b.PREPAYMENTDATE AS prepayment_date,
            b.PREPAYPORTION AS prepay_portion,
            b.PREPAYMETHOD AS prepay_method
        FROM (
            SELECT x.*
            FROM ibh_fct_bond_daily_features x
            JOIN (
                SELECT windcode, MAX(trade_date) AS trade_date
                FROM ibh_fct_bond_daily_features
                WHERE windcode IN ({placeholders})
                GROUP BY windcode
            ) latest
              ON latest.windcode = x.windcode
             AND latest.trade_date = x.trade_date
        ) f
        LEFT JOIN local_gov_bond_basic_info b
          ON b.SEC_NAME = f.bond_short_name
    """
    with conn.cursor() as cur:
        cur.execute(sql, missing_codes)
        rows = cur.fetchall()
    return {row["wind_code"]: row for row in rows}


def serialize_value(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def build_output_rows(
    error_map: dict[str, dict[str, Any]],
    enriched_map: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for code in sorted(error_map):
        enriched = enriched_map.get(code, {})
        row = {
            "wind_code": code,
            "bond_short_name": enriched.get("bond_short_name") or error_map[code].get("reported_sec_name"),
            "issuer_name": enriched.get("issuer_name"),
            "bond_type_cfets": enriched.get("bond_type_cfets"),
            "rate_type": enriched.get("rate_type"),
            "trade_market": enriched.get("trade_market"),
            "latest_trade_date": serialize_value(enriched.get("latest_trade_date")),
            "issue_date": serialize_value(enriched.get("issue_date")),
            "remaining_term_years": serialize_value(enriched.get("remaining_term_years")),
            "carry_date": serialize_value(enriched.get("carry_date")),
            "maturity_date": serialize_value(enriched.get("maturity_date")),
            "term_years": serialize_value(enriched.get("term_years")),
            "interest_frequency": serialize_value(enriched.get("interest_frequency")),
            "repayment_method": enriched.get("repayment_method"),
            "clause": enriched.get("clause"),
            "clause_item": enriched.get("clause_item"),
            "prepayment_date": serialize_value(enriched.get("prepayment_date")),
            "prepay_portion": serialize_value(enriched.get("prepay_portion")),
            "prepay_method": enriched.get("prepay_method"),
            "last_error": error_map[code]["last_error"],
        }
        rows.append(row)
    return rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    headers = [
        "wind_code",
        "bond_short_name",
        "issuer_name",
        "bond_type_cfets",
        "rate_type",
        "trade_market",
        "latest_trade_date",
        "issue_date",
        "remaining_term_years",
        "carry_date",
        "maturity_date",
        "term_years",
        "interest_frequency",
        "repayment_method",
        "clause",
        "clause_item",
        "prepayment_date",
        "prepay_portion",
        "prepay_method",
        "last_error",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    args = parse_args()
    report = load_report(args.report_path)
    error_map = build_missing_error_map(report)
    with connect(args) as conn:
        enriched_map = fetch_enriched_rows(conn, list(error_map))
    rows = build_output_rows(error_map, enriched_map)

    payload = {
        "report_path": str(args.report_path),
        "mapped_targets": report.get("mapped_targets"),
        "loaded_bonds": report.get("loaded_bonds"),
        "missing_bonds": len(rows),
        "rows": rows,
    }

    args.json_output.parent.mkdir(parents=True, exist_ok=True)
    args.json_output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    write_csv(args.csv_output, rows)
    print(
        json.dumps(
            {
                "missing_bonds": len(rows),
                "json_output": str(args.json_output),
                "csv_output": str(args.csv_output),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
