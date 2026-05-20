from __future__ import annotations

from datetime import date
from decimal import Decimal

from china_bond_calculator.wind_time_series import flatten_wind_response, infer_wind_series_metadata


def test_flatten_wind_response_builds_points_by_field_and_date() -> None:
    points = flatten_wind_response(
        source="WindEDB",
        mode="edb",
        wind_code="M1004122",
        fields=["CLOSE"],
        times=[date(2026, 4, 8), date(2026, 4, 9)],
        data=[[1.2345, None]],
    )

    assert len(points) == 2
    assert points[0].wind_code == "M1004122"
    assert points[0].field_name == "CLOSE"
    assert points[0].value_num == Decimal("1.2345")
    assert points[1].value_num is None
    assert points[1].value_text is None


def test_flatten_wind_response_rejects_bad_shapes() -> None:
    try:
        flatten_wind_response(
            source="WindWSD",
            mode="wsd",
            wind_code="TB10Y.WI",
            fields=["CLOSE"],
            times=[date(2026, 4, 8)],
            data=[[1.23, 1.24]],
        )
    except ValueError as exc:
        assert "value count mismatch" in str(exc)
    else:
        raise AssertionError("Expected ValueError")


def test_infer_wind_series_metadata_parses_wi_tenor_from_code() -> None:
    metadata = infer_wind_series_metadata(source="WindWSD_TB_active", mode="wsd", wind_code="TB10Y.WI")

    assert metadata.curve_family == "TB"
    assert metadata.curve_kind == "active"
    assert metadata.tenor_label == "10Y"
    assert metadata.tenor_years == Decimal("10")
    assert metadata.metadata_source == "code_regex"


def test_infer_wind_series_metadata_uses_known_edb_mapping() -> None:
    metadata = infer_wind_series_metadata(source="WindEDB_TB_ytm", mode="edb", wind_code="M1004678")

    assert metadata.curve_family == "TB"
    assert metadata.curve_kind == "ytm"
    assert metadata.tenor_label == "10Y"
    assert metadata.tenor_years == Decimal("10")
    assert metadata.metadata_source == "source_mapping"


def test_infer_wind_series_metadata_maps_fr007_spot_curve() -> None:
    metadata = infer_wind_series_metadata(source="WindEDB_FR007", mode="edb", wind_code="M1016203")

    assert metadata.curve_family == "FR007"
    assert metadata.curve_kind == "spot"
    assert metadata.tenor_label == "0D"
    assert metadata.tenor_years == Decimal("0")
    assert metadata.metadata_source == "source_mapping"
