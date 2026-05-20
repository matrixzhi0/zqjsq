from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path

import yaml

from china_bond_calculator.data import DatabaseConfig
from china_bond_calculator.research.fair_value_panel import build_fixed_fair_value_panel, summarize_panel


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a fixed-bond fair-value panel from SQL and Wind curves.")
    parser.add_argument("--start-date", default="2010-01-01")
    parser.add_argument("--end-date", default="2025-06-30")
    parser.add_argument("--universe-config", type=Path, default=Path("configs") / "universe.yaml")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--output-csv",
        type=Path,
        default=Path("outputs") / "fixed_fair_value_panel.csv",
    )
    parser.add_argument(
        "--report-path",
        type=Path,
        default=Path("artifacts") / "fixed_fair_value_panel_report.json",
    )
    return parser.parse_args()


def parse_iso_date(value: str) -> date:
    return date.fromisoformat(value)


def main() -> None:
    args = parse_args()
    universe_config = yaml.safe_load(args.universe_config.read_text(encoding="utf-8"))
    records = build_fixed_fair_value_panel(
        config=DatabaseConfig.from_env_or_file(args.db_config),
        universe_config=universe_config,
        start_date=parse_iso_date(args.start_date),
        end_date=parse_iso_date(args.end_date),
        limit=args.limit,
    )

    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    with args.output_csv.open("w", newline="", encoding="utf-8") as handle:
        if records:
            writer = csv.DictWriter(handle, fieldnames=list(records[0].to_row().keys()))
            writer.writeheader()
            for record in records:
                writer.writerow(record.to_row())
        else:
            handle.write("")

    summary = summarize_panel(records)
    report = {
        "start_date": args.start_date,
        "end_date": args.end_date,
        "limit": args.limit,
        "output_csv": str(args.output_csv),
        "summary": {
            **summary,
            "min_trade_date": None if summary["min_trade_date"] is None else summary["min_trade_date"].isoformat(),
            "max_trade_date": None if summary["max_trade_date"] is None else summary["max_trade_date"].isoformat(),
        },
    }
    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    args.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
