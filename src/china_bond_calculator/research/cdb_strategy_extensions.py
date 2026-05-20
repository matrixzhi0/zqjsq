from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pymysql

from ..curve import ZeroCurve
from ..data import DatabaseConfig
from .curve_repository import CurveSnapshot, WindCurveRepository
from .eve_panel import bp_to_decimal, front_end_weight, shift_curve_nodes, twist_weight
from .fair_value_panel import build_bucket_rules, classify_bucket
from .strategy_returns import add_months, horizon_to_months, parse_tenor_label, resolve_nearest_exit_date


FLOATING_RATE_HEX = "E6B5AEE58AA8E588A9E78E87"


@dataclass(frozen=True)
class FloatingSelection:
    trade_date: date
    code: str
    issuer_bucket: str
    target_tenor_label: str
    remaining_term_years: float
    bond_short_name: str | None
    issuer_name: str | None
    base_rate: str | None
    spread_pct: float | None
    dv01: float


@dataclass(frozen=True)
class StrategyComparisonRecord:
    strategy_family: str
    issuer_bucket: str
    target_tenor_label: str
    horizon_label: str
    code: str
    bond_short_name: str | None
    issuer_name: str | None
    start_date: date
    realized_end_date: date
    holding_days: int
    remaining_term_years: float
    start_dirty_price: float
    end_dirty_price: float
    coupon_income: float
    principal_income: float
    gross_hpr: float
    excess_return: float
    eve_parallel_up: float
    eve_parallel_down: float
    eve_front_end_up: float
    eve_front_end_down: float
    eve_steepener: float
    eve_flattener: float
    eve_cost: float
    benchmark_index: str | None = None
    hedge_ratio: float | None = None
    swap_entry_rate_pct: float | None = None
    swap_end_rate_pct: float | None = None
    swap_mtm: float | None = None
    residual_dv01: float | None = None

    def to_row(self) -> dict[str, Any]:
        return {
            "strategy_family": self.strategy_family,
            "issuer_bucket": self.issuer_bucket,
            "target_tenor_label": self.target_tenor_label,
            "horizon_label": self.horizon_label,
            "code": self.code,
            "bond_short_name": self.bond_short_name,
            "issuer_name": self.issuer_name,
            "start_date": self.start_date.isoformat(),
            "realized_end_date": self.realized_end_date.isoformat(),
            "holding_days": self.holding_days,
            "remaining_term_years": round(self.remaining_term_years, 8),
            "start_dirty_price": round(self.start_dirty_price, 8),
            "end_dirty_price": round(self.end_dirty_price, 8),
            "coupon_income": round(self.coupon_income, 8),
            "principal_income": round(self.principal_income, 8),
            "gross_hpr": round(self.gross_hpr, 8),
            "excess_return": round(self.excess_return, 8),
            "eve_parallel_up": round(self.eve_parallel_up, 8),
            "eve_parallel_down": round(self.eve_parallel_down, 8),
            "eve_front_end_up": round(self.eve_front_end_up, 8),
            "eve_front_end_down": round(self.eve_front_end_down, 8),
            "eve_steepener": round(self.eve_steepener, 8),
            "eve_flattener": round(self.eve_flattener, 8),
            "eve_cost": round(self.eve_cost, 8),
            "benchmark_index": self.benchmark_index,
            "hedge_ratio": None if self.hedge_ratio is None else round(self.hedge_ratio, 8),
            "swap_entry_rate_pct": None if self.swap_entry_rate_pct is None else round(self.swap_entry_rate_pct, 8),
            "swap_end_rate_pct": None if self.swap_end_rate_pct is None else round(self.swap_end_rate_pct, 8),
            "swap_mtm": None if self.swap_mtm is None else round(self.swap_mtm, 8),
            "residual_dv01": None if self.residual_dv01 is None else round(self.residual_dv01, 8),
        }


def load_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def quote_identifier(identifier: str) -> str:
    return f"`{identifier.replace('`', '``').replace('%', '%%')}`"


def discover_cfets_columns(conn: pymysql.connections.Connection) -> dict[str, str]:
    with conn.cursor(pymysql.cursors.DictCursor) as cur:
        cur.execute("SHOW FULL COLUMNS FROM cfets_daily")
        columns = [row["Field"] for row in cur.fetchall()]
    return {
        "trade_date": columns[0],
        "code": columns[1],
        "clean_price": columns[9],
        "full_price": columns[30],
        "coupon_rate": columns[35],
    }


def load_cfets_history(
    *,
    config: DatabaseConfig,
    codes: list[str],
    start_date: date,
    end_date: date,
) -> dict[tuple[str, date], dict[str, Any]]:
    if not codes:
        return {}
    rows: dict[tuple[str, date], dict[str, Any]] = {}
    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        columns = discover_cfets_columns(conn)
        placeholders = ",".join(["%s"] * len(codes))
        sql = f"""
            SELECT
                c.{quote_identifier(columns["code"])} AS code,
                c.{quote_identifier(columns["trade_date"])} AS trade_date,
                c.{quote_identifier(columns["clean_price"])} AS clean_price,
                c.{quote_identifier(columns["full_price"])} AS full_price,
                c.{quote_identifier(columns["coupon_rate"])} AS coupon_rate
            FROM cfets_daily c
            WHERE c.{quote_identifier(columns["code"])} IN ({placeholders})
              AND c.{quote_identifier(columns["trade_date"])} BETWEEN %s AND %s
              AND c.{quote_identifier(columns["full_price"])} IS NOT NULL
        """
        with conn.cursor() as cur:
            cur.execute(sql, [*codes, start_date, end_date])
            for row in cur.fetchall():
                rows[(row["code"], row["trade_date"])] = row
    return rows


def load_frn_terms(
    *,
    config: DatabaseConfig,
    codes: list[str],
) -> dict[str, dict[str, Any]]:
    if not codes:
        return {}
    rows: dict[str, dict[str, Any]] = {}
    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        placeholders = ",".join(["%s"] * len(codes))
        sql = f"SELECT * FROM wind_frn_terms WHERE wind_code IN ({placeholders})"
        with conn.cursor() as cur:
            cur.execute(sql, codes)
            for row in cur.fetchall():
                rows[row["wind_code"]] = row
    return rows


def load_frn_cashflows(
    *,
    config: DatabaseConfig,
    codes: list[str],
) -> dict[str, list[dict[str, Any]]]:
    mapping: dict[str, list[dict[str, Any]]] = {code: [] for code in codes}
    if not codes:
        return mapping
    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        placeholders = ",".join(["%s"] * len(codes))
        sql = f"""
            SELECT wind_code, cash_flows_date, accrued_interest_per_100, accrued_principal_per_100, cash_flows_per_100
            FROM wind_frn_cashflow
            WHERE wind_code IN ({placeholders})
            ORDER BY wind_code, cash_flows_date
        """
        with conn.cursor() as cur:
            cur.execute(sql, codes)
            for row in cur.fetchall():
                mapping.setdefault(row["wind_code"], []).append(row)
    return mapping


def fetch_cdb_fr007_floating_selections(
    *,
    config: DatabaseConfig,
    universe_config: dict[str, Any],
    target_tenor_labels: list[str],
) -> list[FloatingSelection]:
    rules = build_bucket_rules(universe_config)
    query = """
        SELECT
            f.windcode AS code,
            f.trade_date,
            f.bond_type_cfets,
            f.bond_short_name,
            f.issuer_name,
            f.remaining_term_years,
            c.VOBP_CNBD AS dv01
        FROM ibh_fct_bond_daily_features f
        JOIN ciop c
          ON c.code = f.windcode
         AND c.date = f.trade_date
        WHERE HEX(f.rate_type) = %s
          AND c.VOBP_CNBD IS NOT NULL
        ORDER BY f.trade_date, f.windcode
    """
    raw_rows: list[dict[str, Any]] = []
    with pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        cursorclass=pymysql.cursors.DictCursor,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(query, [FLOATING_RATE_HEX])
            raw_rows = list(cur.fetchall())

    terms = load_frn_terms(config=config, codes=sorted({row["code"] for row in raw_rows}))
    grouped: dict[date, list[dict[str, Any]]] = {}
    for row in raw_rows:
        bucket = classify_bucket(row, rules)
        if bucket is None or bucket.name != "cdb":
            continue
        term = terms.get(row["code"])
        if term is None:
            continue
        base_rate = str(term.get("base_rate") or "")
        if "LPR" in base_rate.upper():
            continue
        row["base_rate"] = term.get("base_rate")
        row["spread_pct"] = term.get("spread_pct")
        grouped.setdefault(row["trade_date"], []).append(row)

    selections: list[FloatingSelection] = []
    for trade_date, candidates in grouped.items():
        for tenor_label in target_tenor_labels:
            target_years = parse_tenor_label(tenor_label)
            chosen = min(
                candidates,
                key=lambda item: (abs(float(item["remaining_term_years"]) - target_years), item["code"]),
            )
            selections.append(
                FloatingSelection(
                    trade_date=trade_date,
                    code=chosen["code"],
                    issuer_bucket="cdb",
                    target_tenor_label=tenor_label,
                    remaining_term_years=float(chosen["remaining_term_years"]),
                    bond_short_name=chosen.get("bond_short_name"),
                    issuer_name=chosen.get("issuer_name"),
                    base_rate=chosen.get("base_rate"),
                    spread_pct=None if chosen.get("spread_pct") is None else float(chosen["spread_pct"]),
                    dv01=float(chosen["dv01"]),
                )
            )
    return selections


def realized_cash_income(cashflows: list[dict[str, Any]], *, start_date: date, end_date: date) -> tuple[float, float]:
    coupon_income = 0.0
    principal_income = 0.0
    for row in cashflows:
        payment_date = row["cash_flows_date"]
        if not (start_date < payment_date <= end_date):
            continue
        coupon_income += float(row.get("accrued_interest_per_100") or 0.0)
        principal_income += float(row.get("accrued_principal_per_100") or 0.0)
    return coupon_income, principal_income


def compute_frn_eve_from_dv01(dv01: float, shock_bp: float) -> tuple[float, float]:
    return -dv01 * shock_bp, dv01 * shock_bp


def swap_annuity(tenor_years: float, discount_curve: ZeroCurve, pay_frequency: int = 4) -> float:
    delta = 1.0 / pay_frequency
    steps = max(int(round(tenor_years * pay_frequency)), 1)
    total = 0.0
    for step in range(1, steps + 1):
        payment_t = min(step * delta, tenor_years)
        accrual = delta if step < steps else tenor_years - delta * (steps - 1)
        total += accrual * discount_curve.discount_factor(payment_t)
    return total


def swap_dv01_abs(tenor_years: float, discount_curve: ZeroCurve) -> float:
    return swap_annuity(tenor_years, discount_curve) * bp_to_decimal(1.0) * 100.0


def resolve_fr007_snapshot(curve_store: Any, value_date: date, *, curve_kind: str) -> CurveSnapshot | None:
    snapshot = curve_store.resolve_snapshot("WindEDB_FR007", value_date)
    if snapshot is None:
        return None
    try:
        return snapshot.filter_points(curve_kind=curve_kind)
    except ValueError:
        return None


def swap_scenario_value(
    *,
    entry_rate: float,
    swap_tenor_years: float,
    spot_snapshot: CurveSnapshot,
    fixing_snapshot: CurveSnapshot,
    weight_fn,
    shift_bp: float,
) -> float:
    spot_curve = shift_curve_nodes(
        spot_snapshot.to_zero_curve(),
        node_shift_fn=lambda tenor_years: bp_to_decimal(shift_bp) * weight_fn(tenor_years),
    )
    fixing_curve = shift_curve_nodes(
        fixing_snapshot.to_zero_curve(),
        node_shift_fn=lambda tenor_years: bp_to_decimal(shift_bp) * weight_fn(tenor_years),
    )
    par_rate = fixing_curve.zero_rate(swap_tenor_years)
    annuity = swap_annuity(swap_tenor_years, spot_curve)
    return (par_rate - entry_rate) * annuity * 100.0


def summarize_comparison_panel(records: list[StrategyComparisonRecord]) -> dict[str, Any]:
    strategy_counts: dict[str, int] = {}
    strategy_metrics: dict[str, dict[str, float]] = {}
    horizon_metrics: dict[str, dict[str, float]] = {}
    for record in records:
        strategy_counts[record.strategy_family] = strategy_counts.get(record.strategy_family, 0) + 1
    grouped_by_strategy: dict[str, list[StrategyComparisonRecord]] = {}
    grouped_by_horizon: dict[tuple[str, str], list[StrategyComparisonRecord]] = {}
    for record in records:
        grouped_by_strategy.setdefault(record.strategy_family, []).append(record)
        grouped_by_horizon.setdefault((record.strategy_family, record.horizon_label), []).append(record)
    for strategy_family, group in grouped_by_strategy.items():
        strategy_metrics[strategy_family] = {
            "avg_gross_hpr": sum(item.gross_hpr for item in group) / len(group),
            "avg_excess_return": sum(item.excess_return for item in group) / len(group),
            "avg_eve_cost": sum(item.eve_cost for item in group) / len(group),
        }
    for (strategy_family, horizon_label), group in grouped_by_horizon.items():
        horizon_metrics[f"{strategy_family}:{horizon_label}"] = {
            "avg_gross_hpr": sum(item.gross_hpr for item in group) / len(group),
            "avg_excess_return": sum(item.excess_return for item in group) / len(group),
            "avg_eve_cost": sum(item.eve_cost for item in group) / len(group),
        }
    return {
        "row_count": len(records),
        "strategy_counts": strategy_counts,
        "strategy_metrics": strategy_metrics,
        "horizon_metrics": horizon_metrics,
        "min_start_date": min((record.start_date for record in records), default=None),
        "max_start_date": max((record.start_date for record in records), default=None),
    }


def build_cdb_strategy_comparison_panel(
    *,
    config: DatabaseConfig,
    universe_config: dict[str, Any],
    strategies_config: dict[str, Any],
    shocks_config: dict[str, Any],
    backtest_config: dict[str, Any],
    fixed_strategy_csv: Path,
    fixed_eve_csv: Path,
) -> list[StrategyComparisonRecord]:
    fixed_strategy_rows = load_csv_rows(fixed_strategy_csv)
    fixed_eve_rows = load_csv_rows(fixed_eve_csv)
    rows = build_base_fixed_records(
        fixed_strategy_rows=fixed_strategy_rows,
        fixed_eve_rows=fixed_eve_rows,
        issuer_bucket="cdb",
    )
    rows.extend(
        build_long_frn_records(
            config=config,
            universe_config=universe_config,
            strategies_config=strategies_config,
            shocks_config=shocks_config,
            backtest_config=backtest_config,
        )
    )
    rows.extend(
        build_fixed_plus_irs_records(
            config=config,
            strategies_config=strategies_config,
            shocks_config=shocks_config,
            fixed_strategy_rows=fixed_strategy_rows,
            fixed_eve_rows=fixed_eve_rows,
            backtest_config=backtest_config,
        )
    )
    return rows


def build_base_fixed_records(
    *,
    fixed_strategy_rows: list[dict[str, str]],
    fixed_eve_rows: list[dict[str, str]],
    issuer_bucket: str,
) -> list[StrategyComparisonRecord]:
    eve_map = {
        (
            row["strategy_family"],
            row["issuer_bucket"],
            row["target_tenor_label"],
            row["horizon_label"],
            row["code"],
            row["start_date"],
        ): row
        for row in fixed_eve_rows
    }
    records: list[StrategyComparisonRecord] = []
    for row in fixed_strategy_rows:
        if row["issuer_bucket"] != issuer_bucket:
            continue
        eve = eve_map.get(
            (
                row["strategy_family"],
                row["issuer_bucket"],
                row["target_tenor_label"],
                row["horizon_label"],
                row["code"],
                row["start_date"],
            )
        )
        if eve is None:
            continue
        records.append(
            StrategyComparisonRecord(
                strategy_family=row["strategy_family"],
                issuer_bucket=issuer_bucket,
                target_tenor_label=row["target_tenor_label"],
                horizon_label=row["horizon_label"],
                code=row["code"],
                bond_short_name=row.get("bond_short_name"),
                issuer_name=row.get("issuer_name"),
                start_date=date.fromisoformat(row["start_date"]),
                realized_end_date=date.fromisoformat(row["realized_end_date"]),
                holding_days=int(row["holding_days"]),
                remaining_term_years=float(eve["remaining_term_years"]),
                start_dirty_price=float(row["start_dirty_price"]),
                end_dirty_price=float(row["end_dirty_price"]),
                coupon_income=float(row["coupon_income"]),
                principal_income=float(row["principal_income"]),
                gross_hpr=float(row["gross_hpr"]),
                excess_return=float(row["excess_return"]),
                eve_parallel_up=float(eve["eve_parallel_up"]),
                eve_parallel_down=float(eve["eve_parallel_down"]),
                eve_front_end_up=float(eve["eve_front_end_up"]),
                eve_front_end_down=float(eve["eve_front_end_down"]),
                eve_steepener=float(eve["eve_steepener"]),
                eve_flattener=float(eve["eve_flattener"]),
                eve_cost=float(eve["eve_cost"]),
            )
        )
    return records


def build_long_frn_records(
    *,
    config: DatabaseConfig,
    universe_config: dict[str, Any],
    strategies_config: dict[str, Any],
    shocks_config: dict[str, Any],
    backtest_config: dict[str, Any],
) -> list[StrategyComparisonRecord]:
    selections = fetch_cdb_fr007_floating_selections(
        config=config,
        universe_config=universe_config,
        target_tenor_labels=list(strategies_config.get("long_frn_tenors", [])),
    )
    if not selections:
        return []
    horizons = list(strategies_config.get("horizons", []))
    codes = sorted({selection.code for selection in selections})
    start_date = min(selection.trade_date for selection in selections)
    end_date = add_months(max(selection.trade_date for selection in selections), max(horizon_to_months(item) for item in horizons))
    cfets_history = load_cfets_history(config=config, codes=codes, start_date=start_date, end_date=end_date)
    cfets_dates = build_date_map(cfets_history)
    cashflow_map = load_frn_cashflows(config=config, codes=codes)
    tc_return = (2.0 * float(backtest_config.get("transaction_cost_bp", {}).get("cdb", 0.0))) / 10000.0
    shock_bp = abs(float(shocks_config.get("parallel", {}).get("up_bp", 225.0)))

    records: list[StrategyComparisonRecord] = []
    for selection in selections:
        start_cfets = cfets_history.get((selection.code, selection.trade_date))
        if start_cfets is None:
            continue
        for horizon_label in horizons:
            target_end_date = add_months(selection.trade_date, horizon_to_months(horizon_label))
            realized_end_date = resolve_nearest_exit_date(cfets_dates.get(selection.code, []), selection.trade_date, target_end_date)
            if realized_end_date is None:
                continue
            end_cfets = cfets_history.get((selection.code, realized_end_date))
            if end_cfets is None:
                continue
            coupon_income, principal_income = realized_cash_income(
                cashflow_map.get(selection.code, []),
                start_date=selection.trade_date,
                end_date=realized_end_date,
            )
            start_dirty = float(start_cfets["full_price"])
            end_dirty = float(end_cfets["full_price"])
            gross_hpr = (end_dirty - start_dirty + coupon_income + principal_income) / start_dirty
            eve_up, eve_down = compute_frn_eve_from_dv01(selection.dv01, shock_bp)
            records.append(
                StrategyComparisonRecord(
                    strategy_family="long_frn",
                    issuer_bucket="cdb",
                    target_tenor_label=selection.target_tenor_label,
                    horizon_label=horizon_label,
                    code=selection.code,
                    bond_short_name=selection.bond_short_name,
                    issuer_name=selection.issuer_name,
                    start_date=selection.trade_date,
                    realized_end_date=realized_end_date,
                    holding_days=(realized_end_date - selection.trade_date).days,
                    remaining_term_years=selection.remaining_term_years,
                    start_dirty_price=start_dirty,
                    end_dirty_price=end_dirty,
                    coupon_income=coupon_income,
                    principal_income=principal_income,
                    gross_hpr=gross_hpr,
                    excess_return=gross_hpr - tc_return,
                    eve_parallel_up=eve_up,
                    eve_parallel_down=eve_down,
                    eve_front_end_up=eve_up,
                    eve_front_end_down=eve_down,
                    eve_steepener=eve_up,
                    eve_flattener=eve_down,
                    eve_cost=max(abs(eve_up), abs(eve_down)),
                    benchmark_index=selection.base_rate,
                )
            )
    return records


def build_fixed_plus_irs_records(
    *,
    config: DatabaseConfig,
    strategies_config: dict[str, Any],
    shocks_config: dict[str, Any],
    fixed_strategy_rows: list[dict[str, str]],
    fixed_eve_rows: list[dict[str, str]],
    backtest_config: dict[str, Any],
) -> list[StrategyComparisonRecord]:
    fixed_strategy_map = {
        (row["target_tenor_label"], row["horizon_label"], row["start_date"], row["code"]): row
        for row in fixed_strategy_rows
        if row["issuer_bucket"] == "cdb" and row["strategy_family"] == "long_fixed"
    }
    fixed_eve_map = {
        (row["target_tenor_label"], row["horizon_label"], row["start_date"], row["code"]): row
        for row in fixed_eve_rows
        if row["issuer_bucket"] == "cdb" and row["strategy_family"] == "long_fixed"
    }
    if not fixed_strategy_map:
        return []
    start_date = min(date.fromisoformat(row["start_date"]) for row in fixed_strategy_map.values())
    end_date = max(date.fromisoformat(row["realized_end_date"]) for row in fixed_strategy_map.values())
    curve_store = WindCurveRepository(config).load_curve_store(
        sources=["WindEDB_FR007"],
        start_date=start_date,
        end_date=end_date,
    )
    tc_return = (2.0 * float(backtest_config.get("transaction_cost_bp", {}).get("cdb", 0.0))) / 10000.0
    front_end = dict(shocks_config.get("front_end", {}))
    curve_shape = dict(shocks_config.get("curve_shape", {}))
    parallel = dict(shocks_config.get("parallel", {}))
    records: list[StrategyComparisonRecord] = []
    for key, fixed_row in fixed_strategy_map.items():
        fixed_eve = fixed_eve_map.get(key)
        if fixed_eve is None:
            continue
        tenor_label, horizon_label, start_date_text, code = key
        trade_date = date.fromisoformat(start_date_text)
        realized_end_date = date.fromisoformat(fixed_row["realized_end_date"])
        spot_snapshot = resolve_fr007_snapshot(curve_store, trade_date, curve_kind="spot")
        fixing_snapshot = resolve_fr007_snapshot(curve_store, trade_date, curve_kind="fixing")
        end_spot_snapshot = resolve_fr007_snapshot(curve_store, realized_end_date, curve_kind="spot")
        end_fixing_snapshot = resolve_fr007_snapshot(curve_store, realized_end_date, curve_kind="fixing")
        if any(
            item is None
            for item in (spot_snapshot, fixing_snapshot, end_spot_snapshot, end_fixing_snapshot)
        ):
            continue
        swap_tenor = parse_tenor_label(tenor_label)
        entry_rate = fixing_snapshot.to_zero_curve().zero_rate(swap_tenor)
        swap_dv01 = swap_dv01_abs(swap_tenor, spot_snapshot.to_zero_curve())
        if swap_dv01 <= 0.0:
            continue
        hedge_ratio = float(fixed_eve["dv01_curve"]) / swap_dv01
        elapsed_years = max((realized_end_date - trade_date).days / 365.2425, 0.0)
        remaining_tenor = max(swap_tenor - elapsed_years, 1.0 / 12.0)
        end_rate = end_fixing_snapshot.to_zero_curve().zero_rate(remaining_tenor)
        end_annuity = swap_annuity(remaining_tenor, end_spot_snapshot.to_zero_curve())
        swap_mtm = (end_rate - entry_rate) * end_annuity * 100.0
        overlay_gross_hpr = float(fixed_row["gross_hpr"]) + hedge_ratio * swap_mtm / float(fixed_row["start_dirty_price"])
        overlay_excess_return = overlay_gross_hpr - tc_return
        scenario_values = {
            "eve_parallel_up": float(fixed_eve["eve_parallel_up"]) + hedge_ratio * swap_scenario_value(
                entry_rate=entry_rate,
                swap_tenor_years=swap_tenor,
                spot_snapshot=spot_snapshot,
                fixing_snapshot=fixing_snapshot,
                weight_fn=lambda tenor_years: 1.0,
                shift_bp=float(parallel.get("up_bp", 225.0)),
            ),
            "eve_parallel_down": float(fixed_eve["eve_parallel_down"]) + hedge_ratio * swap_scenario_value(
                entry_rate=entry_rate,
                swap_tenor_years=swap_tenor,
                spot_snapshot=spot_snapshot,
                fixing_snapshot=fixing_snapshot,
                weight_fn=lambda tenor_years: 1.0,
                shift_bp=float(parallel.get("down_bp", -225.0)),
            ),
            "eve_front_end_up": float(fixed_eve["eve_front_end_up"]) + hedge_ratio * swap_scenario_value(
                entry_rate=entry_rate,
                swap_tenor_years=swap_tenor,
                spot_snapshot=spot_snapshot,
                fixing_snapshot=fixing_snapshot,
                weight_fn=lambda tenor_years: front_end_weight(
                    tenor_years,
                    full_tenor_years=float(front_end.get("full_tenor_years", 2.0)),
                    fade_end_years=float(front_end.get("fade_end_years", 5.0)),
                ),
                shift_bp=float(front_end.get("up_bp", 225.0)),
            ),
            "eve_front_end_down": float(fixed_eve["eve_front_end_down"]) + hedge_ratio * swap_scenario_value(
                entry_rate=entry_rate,
                swap_tenor_years=swap_tenor,
                spot_snapshot=spot_snapshot,
                fixing_snapshot=fixing_snapshot,
                weight_fn=lambda tenor_years: front_end_weight(
                    tenor_years,
                    full_tenor_years=float(front_end.get("full_tenor_years", 2.0)),
                    fade_end_years=float(front_end.get("fade_end_years", 5.0)),
                ),
                shift_bp=float(front_end.get("down_bp", -225.0)),
            ),
            "eve_steepener": float(fixed_eve["eve_steepener"]) + hedge_ratio * swap_scenario_value(
                entry_rate=entry_rate,
                swap_tenor_years=swap_tenor,
                spot_snapshot=spot_snapshot,
                fixing_snapshot=fixing_snapshot,
                weight_fn=lambda tenor_years: twist_weight(
                    tenor_years,
                    short_end_years=float(curve_shape.get("short_end_years", 2.0)),
                    long_end_years=float(curve_shape.get("long_end_years", 10.0)),
                ),
                shift_bp=float(curve_shape.get("steepener_bp", 225.0)),
            ),
            "eve_flattener": float(fixed_eve["eve_flattener"]) + hedge_ratio * swap_scenario_value(
                entry_rate=entry_rate,
                swap_tenor_years=swap_tenor,
                spot_snapshot=spot_snapshot,
                fixing_snapshot=fixing_snapshot,
                weight_fn=lambda tenor_years: twist_weight(
                    tenor_years,
                    short_end_years=float(curve_shape.get("short_end_years", 2.0)),
                    long_end_years=float(curve_shape.get("long_end_years", 10.0)),
                ),
                shift_bp=float(curve_shape.get("flattener_bp", -225.0)),
            ),
        }
        records.append(
            StrategyComparisonRecord(
                strategy_family="fixed_plus_irs",
                issuer_bucket="cdb",
                target_tenor_label=tenor_label,
                horizon_label=horizon_label,
                code=code,
                bond_short_name=fixed_row.get("bond_short_name"),
                issuer_name=fixed_row.get("issuer_name"),
                start_date=trade_date,
                realized_end_date=realized_end_date,
                holding_days=int(fixed_row["holding_days"]),
                remaining_term_years=float(fixed_eve["remaining_term_years"]),
                start_dirty_price=float(fixed_row["start_dirty_price"]),
                end_dirty_price=float(fixed_row["end_dirty_price"]),
                coupon_income=float(fixed_row["coupon_income"]),
                principal_income=float(fixed_row["principal_income"]),
                gross_hpr=overlay_gross_hpr,
                excess_return=overlay_excess_return,
                eve_parallel_up=scenario_values["eve_parallel_up"],
                eve_parallel_down=scenario_values["eve_parallel_down"],
                eve_front_end_up=scenario_values["eve_front_end_up"],
                eve_front_end_down=scenario_values["eve_front_end_down"],
                eve_steepener=scenario_values["eve_steepener"],
                eve_flattener=scenario_values["eve_flattener"],
                eve_cost=max(abs(value) for value in scenario_values.values()),
                benchmark_index="FR007",
                hedge_ratio=hedge_ratio,
                swap_entry_rate_pct=entry_rate * 100.0,
                swap_end_rate_pct=end_rate * 100.0,
                swap_mtm=swap_mtm,
                residual_dv01=float(fixed_eve["dv01_curve"]) - hedge_ratio * swap_dv01,
            )
        )
    return records


def build_date_map(values: dict[tuple[str, date], dict[str, Any]]) -> dict[str, list[date]]:
    mapping: dict[str, list[date]] = {}
    for code, obs_date in values:
        mapping.setdefault(code, []).append(obs_date)
    for dates in mapping.values():
        dates.sort()
    return mapping
