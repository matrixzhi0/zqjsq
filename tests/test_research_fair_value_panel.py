from __future__ import annotations

from datetime import date

from china_bond_calculator.research.curve_repository import CurvePoint, CurveSnapshot
from china_bond_calculator.research.fair_value_panel import BucketRule, build_bucket_rules, classify_bucket


def test_curve_snapshot_interpolates_between_nodes() -> None:
    snapshot = CurveSnapshot(
        source="WindEDB_TB_ytm",
        curve_date=date(2025, 6, 30),
        points=(
            CurvePoint(
                source="WindEDB_TB_ytm",
                obs_time=date(2025, 6, 30),
                tenor_label="1Y",
                tenor_years=1.0,
                value_pct=1.2,
                curve_family="TB",
                curve_kind="ytm",
                wind_code="M1",
            ),
            CurvePoint(
                source="WindEDB_TB_ytm",
                obs_time=date(2025, 6, 30),
                tenor_label="3Y",
                tenor_years=3.0,
                value_pct=1.6,
                curve_family="TB",
                curve_kind="ytm",
                wind_code="M2",
            ),
        ),
    )

    value_pct, clamped = snapshot.interpolate_value_pct(2.0)

    assert value_pct == 1.4
    assert clamped is False


def test_curve_snapshot_clamps_outside_range() -> None:
    snapshot = CurveSnapshot(
        source="WindEDB_TB_ytm",
        curve_date=date(2025, 6, 30),
        points=(
            CurvePoint("WindEDB_TB_ytm", date(2025, 6, 30), "1Y", 1.0, 1.2, "TB", "ytm", "M1"),
            CurvePoint("WindEDB_TB_ytm", date(2025, 6, 30), "3Y", 3.0, 1.6, "TB", "ytm", "M2"),
        ),
    )

    value_pct, clamped = snapshot.interpolate_value_pct(0.25)

    assert value_pct == 1.2
    assert clamped is True


def test_build_bucket_rules_and_classify_local_gov() -> None:
    config = {
        "fixed_income_research": {
            "asset_buckets": {
                "local_gov": {
                    "labels": ["地方政府债"],
                    "benchmark_source": "WindEDB_TB_ytm",
                    "benchmark_curve_kind": "ytm",
                    "benchmark_proxy": "treasury_ytm_proxy",
                }
            }
        }
    }

    rules = build_bucket_rules(config)
    match = classify_bucket(
        {
            "bond_type_cfets": "地方政府债",
            "bond_short_name": "25四川26",
            "issuer_name": "四川省人民政府",
            "code": "809239.IB",
        },
        rules,
    )

    assert match == BucketRule(
        name="local_gov",
        labels=("地方政府债",),
        benchmark_source="WindEDB_TB_ytm",
        benchmark_curve_kind="ytm",
        benchmark_proxy="treasury_ytm_proxy",
        text_contains_any=(),
        uses_benchmark_proxy=True,
    )


def test_classify_bucket_matches_cdb_by_text() -> None:
    rules = [
        BucketRule(
            name="cdb",
            labels=("金融债",),
            benchmark_source="WindEDB_CDB_ytm",
            benchmark_curve_kind="ytm",
            benchmark_proxy="cdb_ytm",
            text_contains_any=("国开", "国家开发银行"),
        )
    ]

    match = classify_bucket(
        {
            "bond_type_cfets": "金融债",
            "bond_short_name": "24国开15",
            "issuer_name": "国家开发银行",
            "code": "240215.IB",
        },
        rules,
    )

    assert match is not None
    assert match.name == "cdb"
