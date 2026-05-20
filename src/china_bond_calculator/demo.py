from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path

from .conventions import CFETS_CNBD
from .curve import CurveNode, InterpolationMethod, ZeroCurve
from .data import BondDataRepository, DatabaseConfig
from .models import YieldScenario
from .portfolio import PortfolioPricer
from .pricer import ChinaBondPricer


def parse_date(value: str | None) -> date | None:
    if value is None:
        return None
    return date.fromisoformat(value)


def parse_curve_nodes(raw: str) -> list[CurveNode]:
    nodes: list[CurveNode] = []
    for item in raw.split(","):
        tenor_raw, rate_raw = item.split(":")
        nodes.append(CurveNode(tenor_years=float(tenor_raw), zero_rate=float(rate_raw)))
    return nodes


def parse_holdings(raw: str) -> dict[str, float]:
    holdings: dict[str, float] = {}
    for item in raw.split(","):
        code, amount = item.split(":")
        holdings[code.strip()] = float(amount)
    return holdings


def load_curve_nodes_from_file(path: str) -> list[CurveNode]:
    nodes: list[CurveNode] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            nodes.append(CurveNode(tenor_years=float(row["tenor_years"]), zero_rate=float(row["zero_rate"])))
    return nodes


def load_position_rows_from_file(path: str) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            payload: dict[str, object] = {
                "code": row["code"].strip(),
                "face_amount": float(row["face_amount"]),
            }
            if row.get("position_id"):
                payload["position_id"] = row["position_id"].strip()
            if row.get("valuation_spread_bp"):
                payload["valuation_spread_bp"] = float(row["valuation_spread_bp"])
            rows.append(payload)
    return rows


def build_curve(args: argparse.Namespace) -> ZeroCurve | None:
    raw_nodes = args.curve
    if raw_nodes is None and args.curve_file is None:
        return None
    nodes = parse_curve_nodes(raw_nodes) if raw_nodes else load_curve_nodes_from_file(args.curve_file)
    return ZeroCurve(nodes=nodes, interpolation=InterpolationMethod(args.curve_interpolation))


def position_payload(portfolio_result) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in portfolio_result.positions:
        rows.append(
            {
                "position_id": item.position_id,
                "code": item.code,
                "face_amount": round(item.face_amount, 6),
                "clean_price": round(item.pricing.clean_price, 6),
                "dirty_price": round(item.pricing.dirty_price, 6),
                "accrued_interest": round(item.pricing.accrued_interest, 6),
                "ytm_pct": round(item.pricing.ytm * 100.0, 6),
                "modified_duration": round(item.pricing.modified_duration, 6),
                "dv01": round(item.pricing.dv01, 6),
                "convexity": round(item.pricing.convexity, 6),
                "clean_value": round(item.clean_value, 6),
                "dirty_value": round(item.dirty_value, 6),
                "dv01_value": round(item.dv01_value, 6),
                "valuation_spread_bp": item.metadata.get("valuation_spread_bp", 0.0),
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="China bond calculator demo")
    parser.add_argument("--code", help="Bond code in ciop / feature table, e.g. 809239.IB")
    parser.add_argument("--trade-date", help="Trade date in YYYY-MM-DD")
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--curve", help="Optional zero curve nodes like 0.5:0.015,1:0.016,3:0.018")
    parser.add_argument("--curve-file", help="CSV curve file with columns tenor_years,zero_rate")
    parser.add_argument(
        "--curve-interpolation",
        default=InterpolationMethod.HERMITE.value,
        choices=[item.value for item in InterpolationMethod],
        help="Interpolation for --curve / --curve-file",
    )
    parser.add_argument("--holdings", help="Optional portfolio holdings like 809239.IB:1000000,809236.IB:500000")
    parser.add_argument("--positions-file", help="Optional CSV with columns code,face_amount[,position_id,valuation_spread_bp]")
    parser.add_argument("--parallel-shift-bp", type=float, default=0.0, help="Optional parallel shift for portfolio scenario")
    args = parser.parse_args()

    repository = BondDataRepository(DatabaseConfig.from_env_or_file(args.db_config))
    curve = build_curve(args)

    if args.positions_file:
        trade_date = parse_date(args.trade_date)
        if trade_date is None:
            raise SystemExit("--trade-date is required when --positions-file is supplied")
        positions = repository.build_positions_from_rows(load_position_rows_from_file(args.positions_file), trade_date=trade_date)
        portfolio_pricer = PortfolioPricer()
        if curve is None:
            result = portfolio_pricer.price_positions_from_ytm(positions, trade_date, CFETS_CNBD)
            mode = "ytm"
        else:
            result = portfolio_pricer.price_positions_from_curve(positions, trade_date, curve, CFETS_CNBD)
            mode = "curve"
        payload = {
            "mode": mode,
            "trade_date": trade_date.isoformat(),
            "summary": {
                "position_count": len(result.positions),
                "total_face_amount": round(result.total_face_amount, 6),
                "total_clean_value": round(result.total_clean_value, 6),
                "total_dirty_value": round(result.total_dirty_value, 6),
                "total_accrued_value": round(result.total_accrued_value, 6),
                "total_dv01": round(result.total_dv01, 6),
                "total_convexity_value": round(result.total_convexity_value, 6),
                "weighted_convexity": round(result.weighted_convexity, 6),
                "weighted_modified_duration": round(result.weighted_modified_duration, 6),
            },
            "positions": position_payload(result),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    if args.holdings:
        trade_date = parse_date(args.trade_date)
        if trade_date is None:
            raise SystemExit("--trade-date is required when --holdings is supplied")
        positions = repository.build_positions(parse_holdings(args.holdings), trade_date=trade_date)
        portfolio_pricer = PortfolioPricer()
        if curve is None:
            base = portfolio_pricer.price_positions_from_ytm(positions, trade_date, CFETS_CNBD)
            mode = "ytm"
        else:
            base = portfolio_pricer.price_positions_from_curve(positions, trade_date, curve, CFETS_CNBD)
            mode = "curve"
        payload: dict[str, object] = {
            "mode": mode,
            "portfolio_base": {
                "trade_date": trade_date.isoformat(),
                "position_count": len(base.positions),
                "total_face_amount": round(base.total_face_amount, 6),
                "total_clean_value": round(base.total_clean_value, 6),
                "total_dirty_value": round(base.total_dirty_value, 6),
                "total_accrued_value": round(base.total_accrued_value, 6),
                "total_dv01": round(base.total_dv01, 6),
                "total_convexity_value": round(base.total_convexity_value, 6),
                "weighted_convexity": round(base.weighted_convexity, 6),
                "weighted_modified_duration": round(base.weighted_modified_duration, 6),
                "positions": position_payload(base),
            }
        }
        if args.parallel_shift_bp != 0.0 and curve is None:
            scenario_result = portfolio_pricer.apply_yield_scenario(
                positions=positions,
                settlement_date=trade_date,
                scenario=YieldScenario(name=f"parallel_{args.parallel_shift_bp:+.1f}bp", parallel_shift_bp=args.parallel_shift_bp),
                convention=CFETS_CNBD,
            )
            payload["portfolio_scenario"] = {
                "name": scenario_result.scenario.name,
                "parallel_shift_bp": args.parallel_shift_bp,
                "shocked_dirty_value": round(scenario_result.shocked.total_dirty_value, 6),
                "shocked_clean_value": round(scenario_result.shocked.total_clean_value, 6),
                "pnl_dirty_value": round(scenario_result.pnl_dirty_value, 6),
                "pnl_clean_value": round(scenario_result.pnl_clean_value, 6),
            }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    sample = repository.build_sample(code=args.code, trade_date=parse_date(args.trade_date))

    pricer = ChinaBondPricer()
    pricing = pricer.price_from_ytm(
        terms=sample.terms,
        ytm=sample.ciop.yield_decimal,
        settlement_date=sample.feature.trade_date,
        convention=CFETS_CNBD,
    )

    payload = {
        "sample_terms": {
            "code": sample.terms.code,
            "name": sample.terms.name,
            "issue_date": sample.terms.issue_date.isoformat(),
            "maturity_date": sample.terms.maturity_date.isoformat(),
            "coupon_rate_pct": round(sample.terms.coupon_rate * 100.0, 6),
            "coupon_frequency": sample.terms.coupon_frequency,
            "inferred_original_tenor_years": round(sample.inferred_original_tenor_years, 6),
            "frequency_fit_error": round(sample.frequency_fit_error, 6),
            "issue_code": sample.terms.issue_code,
            "source_table": sample.terms.source_table,
        },
        "ciop_reference": {
            "trade_date": sample.ciop.trade_date.isoformat(),
            "yield_pct": sample.ciop.yield_pct,
            "net_price": sample.ciop.net_price,
            "modified_duration": sample.ciop.modified_duration,
            "convexity": sample.ciop.convexity,
            "vobp": sample.ciop.vobp,
        },
        "calculator_output": {
            "clean_price": round(pricing.clean_price, 6),
            "dirty_price": round(pricing.dirty_price, 6),
            "accrued_interest": round(pricing.accrued_interest, 6),
            "ytm_pct": round(pricing.ytm * 100.0, 6),
            "modified_duration": round(pricing.modified_duration, 6),
            "dv01": round(pricing.dv01, 6),
            "convexity": round(pricing.convexity, 6),
        },
        "diff_vs_ciop": {
            "clean_price": round(pricing.clean_price - sample.ciop.net_price, 6),
            "modified_duration": round(pricing.modified_duration - sample.ciop.modified_duration, 6),
            "convexity": round(pricing.convexity - sample.ciop.convexity, 6),
            "dv01_minus_vobp": round(pricing.dv01 - sample.ciop.vobp, 6),
        },
    }

    if sample.primary_issue is not None:
        payload["primary_issue_match"] = {
            "primary_code": sample.primary_issue.primary_code,
            "bond_short_name": sample.primary_issue.bond_short_name,
            "issue_start_date": sample.primary_issue.issue_start_date.isoformat() if sample.primary_issue.issue_start_date else None,
            "interest_start_date": sample.primary_issue.interest_start_date.isoformat() if sample.primary_issue.interest_start_date else None,
            "due_date": sample.primary_issue.due_date.isoformat() if sample.primary_issue.due_date else None,
            "coupon_rate_pct": sample.primary_issue.coupon_rate_pct,
            "pay_interest_num": sample.primary_issue.pay_interest_num,
            "match_score": round(sample.primary_issue.match_score, 6),
        }

    if curve is not None:
        curve_pricing = pricer.price_from_curve(
            terms=sample.terms,
            settlement_date=sample.feature.trade_date,
            curve=curve,
            convention=CFETS_CNBD,
        )
        payload["curve_output"] = {
            "clean_price": round(curve_pricing.clean_price, 6),
            "dirty_price": round(curve_pricing.dirty_price, 6),
            "implied_ytm_pct": round(curve_pricing.ytm * 100.0, 6),
            "modified_duration": round(curve_pricing.modified_duration, 6),
            "dv01": round(curve_pricing.dv01, 6),
            "convexity": round(curve_pricing.convexity, 6),
        }

    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
