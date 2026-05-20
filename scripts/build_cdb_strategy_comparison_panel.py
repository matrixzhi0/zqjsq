from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import yaml

from china_bond_calculator.data import DatabaseConfig
from china_bond_calculator.research.cdb_strategy_extensions import (
    build_cdb_strategy_comparison_panel,
    summarize_comparison_panel,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build CDB strategy comparison panel including FRN and IRS overlay.")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument(
        "--universe-config",
        type=Path,
        default=Path("configs") / "universe.yaml",
    )
    parser.add_argument(
        "--strategies-config",
        type=Path,
        default=Path("configs") / "strategies.yaml",
    )
    parser.add_argument(
        "--shocks-config",
        type=Path,
        default=Path("configs") / "shocks.yaml",
    )
    parser.add_argument(
        "--backtest-config",
        type=Path,
        default=Path("configs") / "backtest.yaml",
    )
    parser.add_argument(
        "--fixed-strategy-csv",
        type=Path,
        default=Path("outputs") / "fixed_strategy_return_panel.csv",
    )
    parser.add_argument(
        "--fixed-eve-csv",
        type=Path,
        default=Path("outputs") / "fixed_eve_panel.csv",
    )
    parser.add_argument(
        "--output-csv",
        type=Path,
        default=Path("outputs") / "cdb_strategy_comparison_panel.csv",
    )
    parser.add_argument(
        "--report-path",
        type=Path,
        default=Path("artifacts") / "cdb_strategy_comparison_panel_report.json",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    universe_config = yaml.safe_load(args.universe_config.read_text(encoding="utf-8"))
    strategies_config = yaml.safe_load(args.strategies_config.read_text(encoding="utf-8"))
    shocks_config = yaml.safe_load(args.shocks_config.read_text(encoding="utf-8"))
    backtest_config = yaml.safe_load(args.backtest_config.read_text(encoding="utf-8"))
    records = build_cdb_strategy_comparison_panel(
        config=DatabaseConfig.from_env_or_file(args.db_config),
        universe_config=universe_config,
        strategies_config=strategies_config,
        shocks_config=shocks_config,
        backtest_config=backtest_config,
        fixed_strategy_csv=args.fixed_strategy_csv,
        fixed_eve_csv=args.fixed_eve_csv,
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

    summary = summarize_comparison_panel(records)
    report = {
        "output_csv": str(args.output_csv),
        "summary": {
            **summary,
            "min_start_date": None if summary["min_start_date"] is None else summary["min_start_date"].isoformat(),
            "max_start_date": None if summary["max_start_date"] is None else summary["max_start_date"].isoformat(),
        },
        "assumptions": [
            "long_frn is limited to CDB floating-rate bonds whose Wind base_rate does not contain LPR.",
            "FRN return uses CFETS full price and realized Wind cashflow rows.",
            "FRN EVE uses ciop DV01 as a short-end sensitivity proxy under 225bp shocks.",
            "fixed_plus_irs uses an idealized pay-fixed FR007 swap synthesized from FR007 curves.",
        ],
    }
    args.report_path.parent.mkdir(parents=True, exist_ok=True)
    args.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
