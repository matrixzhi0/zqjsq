from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any


@dataclass(frozen=True)
class WindTimeSeriesPoint:
    source: str
    mode: str
    wind_code: str
    field_name: str
    obs_time: date | datetime
    value_num: Decimal | None
    value_text: str | None
    fetched_at: datetime


@dataclass(frozen=True)
class WindSeriesMetadata:
    source: str
    mode: str
    wind_code: str
    curve_family: str | None
    curve_kind: str | None
    issuer_bucket: str | None
    tenor_label: str | None
    tenor_years: Decimal | None
    display_name: str | None
    metadata_source: str
    updated_at: datetime


STANDARD_TENORS: tuple[tuple[str, str], ...] = (
    ("0D", "0"),
    ("1M", "0.083333333333"),
    ("3M", "0.25"),
    ("6M", "0.5"),
    ("9M", "0.75"),
    ("1Y", "1"),
    ("2Y", "2"),
    ("3Y", "3"),
    ("4Y", "4"),
    ("5Y", "5"),
    ("6Y", "6"),
    ("7Y", "7"),
    ("8Y", "8"),
    ("9Y", "9"),
    ("10Y", "10"),
    ("15Y", "15"),
    ("20Y", "20"),
    ("30Y", "30"),
    ("50Y", "50"),
)

FR007_SPOT_TENORS: tuple[tuple[str, str], ...] = (
    ("0D", "0"),
    ("1M", "0.083333333333"),
    ("3M", "0.25"),
    ("6M", "0.5"),
    ("9M", "0.75"),
    ("1Y", "1"),
    ("2Y", "2"),
    ("3Y", "3"),
    ("4Y", "4"),
    ("5Y", "5"),
    ("7Y", "7"),
    ("10Y", "10"),
)

FR007_FIXING_TENORS: tuple[tuple[str, str], ...] = FR007_SPOT_TENORS[1:]

TREASURY_YTM_CODES: tuple[str, ...] = (
    "M1004136",
    "M1004677",
    "M1004829",
    "S0059741",
    "S0059742",
    "S0059743",
    "S0059744",
    "S0059745",
    "S0059746",
    "M0057946",
    "S0059747",
    "M0057947",
    "S0059748",
    "M1000165",
    "M1004678",
    "S0059749",
    "S0059750",
    "S0059751",
    "S0059752",
)

CDB_YTM_CODES: tuple[str, ...] = (
    "M1004258",
    "M1004687",
    "M1004259",
    "M1004260",
    "M1004261",
    "M1004262",
    "M1004263",
    "M1004264",
    "M1004265",
    "M1004266",
    "M1004267",
    "M1004268",
    "M1004269",
    "M1004270",
    "M1004688",
    "M1004271",
    "M1004272",
    "M1004273",
    "M1004274",
)

FR007_FIXING_CODES: tuple[str, ...] = (
    "M1004122",
    "M1004123",
    "M1004124",
    "M1004125",
    "M1004126",
    "M1004127",
    "M1004128",
    "M1004129",
    "M1004130",
    "M1004131",
    "M1004132",
)

FR007_SPOT_CODES: tuple[str, ...] = (
    "M1016203",
    "M1016204",
    "M1016205",
    "M1016206",
    "M1016207",
    "M1016208",
    "M1016209",
    "M1016210",
    "M1016211",
    "M1016212",
    "M1016213",
    "M1016214",
)

SERIES_FAMILY_NAMES: dict[str, str] = {
    "TB": "Treasury",
    "CDB": "CDB",
    "FR007": "FR007",
}

SERIES_ISSUER_BUCKETS: dict[str, str] = {
    "TB": "treasury",
    "CDB": "policy_bank",
    "FR007": "repo",
}

KNOWN_SOURCE_CODE_METADATA: dict[str, dict[str, dict[str, str]]] = {}


def _register_known_source(
    *,
    source: str,
    codes: tuple[str, ...],
    tenors: tuple[tuple[str, str], ...],
    curve_family: str,
    curve_kind: str,
) -> None:
    if len(codes) != len(tenors):
        raise ValueError(f"Source {source} code/tenor count mismatch: {len(codes)} vs {len(tenors)}")
    source_mapping: dict[str, dict[str, str]] = {}
    for wind_code, (tenor_label, tenor_years) in zip(codes, tenors, strict=True):
        family_name = SERIES_FAMILY_NAMES[curve_family]
        source_mapping[wind_code] = {
            "curve_family": curve_family,
            "curve_kind": curve_kind,
            "issuer_bucket": SERIES_ISSUER_BUCKETS[curve_family],
            "tenor_label": tenor_label,
            "tenor_years": tenor_years,
            "display_name": f"{family_name} {curve_kind} {tenor_label}",
            "metadata_source": "source_mapping",
        }
    KNOWN_SOURCE_CODE_METADATA[source] = source_mapping


_register_known_source(
    source="WindEDB_TB_ytm",
    codes=TREASURY_YTM_CODES,
    tenors=STANDARD_TENORS,
    curve_family="TB",
    curve_kind="ytm",
)
_register_known_source(
    source="WindEDB_CDB_ytm",
    codes=CDB_YTM_CODES,
    tenors=STANDARD_TENORS,
    curve_family="CDB",
    curve_kind="ytm",
)
_register_known_source(
    source="WindEDB_FR007",
    codes=FR007_FIXING_CODES,
    tenors=FR007_FIXING_TENORS,
    curve_family="FR007",
    curve_kind="fixing",
)
_register_known_source(
    source="WindEDB_FR007_spot",
    codes=FR007_SPOT_CODES,
    tenors=FR007_SPOT_TENORS,
    curve_family="FR007",
    curve_kind="spot",
)


def flatten_wind_response(
    *,
    source: str,
    mode: str,
    wind_code: str,
    fields: list[str],
    times: list[date | datetime],
    data: list[list[Any]],
    fetched_at: datetime | None = None,
) -> list[WindTimeSeriesPoint]:
    if fetched_at is None:
        fetched_at = datetime.now()
    if len(fields) != len(data):
        raise ValueError(f"Wind response shape mismatch for {wind_code}: {len(fields)} fields vs {len(data)} arrays")

    points: list[WindTimeSeriesPoint] = []
    for field_name, values in zip(fields, data, strict=True):
        if len(values) != len(times):
            raise ValueError(
                f"Wind response value count mismatch for {wind_code}/{field_name}: {len(values)} vs {len(times)}"
            )
        for obs_time, raw_value in zip(times, values, strict=True):
            points.append(
                WindTimeSeriesPoint(
                    source=source,
                    mode=mode,
                    wind_code=wind_code,
                    field_name=field_name,
                    obs_time=obs_time,
                    value_num=_to_decimal(raw_value),
                    value_text=_to_text(raw_value),
                    fetched_at=fetched_at,
                )
            )
    return points


def point_to_row(point: WindTimeSeriesPoint) -> dict[str, Any]:
    return {
        "source": point.source,
        "mode": point.mode,
        "wind_code": point.wind_code,
        "field_name": point.field_name,
        "obs_time": point.obs_time,
        "value_num": point.value_num,
        "value_text": point.value_text,
        "fetched_at": point.fetched_at,
    }


def infer_wind_series_metadata(
    *,
    source: str,
    mode: str,
    wind_code: str,
    updated_at: datetime | None = None,
) -> WindSeriesMetadata:
    if updated_at is None:
        updated_at = datetime.now()

    known_mapping = KNOWN_SOURCE_CODE_METADATA.get(source, {}).get(wind_code)
    if known_mapping is None and source == "WindEDB_FR007":
        known_mapping = KNOWN_SOURCE_CODE_METADATA["WindEDB_FR007_spot"].get(wind_code)
    if known_mapping is not None:
        return WindSeriesMetadata(
            source=source,
            mode=mode,
            wind_code=wind_code,
            curve_family=known_mapping["curve_family"],
            curve_kind=known_mapping["curve_kind"],
            issuer_bucket=known_mapping["issuer_bucket"],
            tenor_label=known_mapping["tenor_label"],
            tenor_years=Decimal(known_mapping["tenor_years"]),
            display_name=known_mapping["display_name"],
            metadata_source=known_mapping["metadata_source"],
            updated_at=updated_at,
        )

    wi_match = _match_wi_curve(wind_code)
    if wi_match is not None:
        curve_family, tenor_label, tenor_years = wi_match
        curve_kind = _infer_curve_kind_from_source(source)
        family_name = SERIES_FAMILY_NAMES.get(curve_family, curve_family)
        return WindSeriesMetadata(
            source=source,
            mode=mode,
            wind_code=wind_code,
            curve_family=curve_family,
            curve_kind=curve_kind,
            issuer_bucket=SERIES_ISSUER_BUCKETS.get(curve_family),
            tenor_label=tenor_label,
            tenor_years=tenor_years,
            display_name=f"{family_name} {curve_kind} {tenor_label}",
            metadata_source="code_regex",
            updated_at=updated_at,
        )

    ir_match = _match_fr007_ir_curve(wind_code)
    if ir_match is not None:
        tenor_label, tenor_years = ir_match
        curve_kind = "spot"
        return WindSeriesMetadata(
            source=source,
            mode=mode,
            wind_code=wind_code,
            curve_family="FR007",
            curve_kind=curve_kind,
            issuer_bucket=SERIES_ISSUER_BUCKETS["FR007"],
            tenor_label=tenor_label,
            tenor_years=tenor_years,
            display_name=f"FR007 {curve_kind} {tenor_label}",
            metadata_source="code_regex",
            updated_at=updated_at,
        )

    return WindSeriesMetadata(
        source=source,
        mode=mode,
        wind_code=wind_code,
        curve_family=None,
        curve_kind=None,
        issuer_bucket=None,
        tenor_label=None,
        tenor_years=None,
        display_name=None,
        metadata_source="unmapped",
        updated_at=updated_at,
    )


def metadata_to_row(metadata: WindSeriesMetadata) -> dict[str, Any]:
    return {
        "source": metadata.source,
        "mode": metadata.mode,
        "wind_code": metadata.wind_code,
        "curve_family": metadata.curve_family,
        "curve_kind": metadata.curve_kind,
        "issuer_bucket": metadata.issuer_bucket,
        "tenor_label": metadata.tenor_label,
        "tenor_years": metadata.tenor_years,
        "display_name": metadata.display_name,
        "metadata_source": metadata.metadata_source,
        "updated_at": metadata.updated_at,
    }


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        text = str(value)
    else:
        text = str(value).strip()
    if not text or text.lower() == "nan":
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _to_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    if not text or text.lower() == "nan":
        return None
    return text


def _match_wi_curve(wind_code: str) -> tuple[str, str, Decimal] | None:
    if not wind_code.endswith(".WI"):
        return None
    stem = wind_code[:-3]
    index = 0
    while index < len(stem) and stem[index].isalpha():
        index += 1
    family = stem[:index]
    tenor_token = stem[index:]
    if not family or len(tenor_token) < 2:
        return None
    unit = tenor_token[-1]
    value = tenor_token[:-1]
    if not value.isdigit():
        return None
    tenor_label, tenor_years = _parse_numeric_tenor(value=value, unit=unit)
    if tenor_label is None:
        return None
    return family, tenor_label, tenor_years


def _match_fr007_ir_curve(wind_code: str) -> tuple[str, Decimal] | None:
    if not wind_code.endswith(".IR"):
        return None
    stem = wind_code[:-3]
    if stem == "FR007":
        return "0D", Decimal("0")
    if not stem.startswith("FR007S"):
        return None
    tenor_token = stem[len("FR007S") :]
    if len(tenor_token) < 2:
        return None
    unit = tenor_token[-1]
    value = tenor_token[:-1]
    return _parse_numeric_tenor(value=value, unit=unit)


def _parse_numeric_tenor(*, value: str, unit: str) -> tuple[str, Decimal] | None:
    if not value.isdigit():
        return None
    numeric = int(value)
    if unit == "Y":
        return f"{numeric}Y", Decimal(str(numeric))
    if unit == "M":
        tenor_years = Decimal(str(numeric)) / Decimal("12")
        return f"{numeric}M", tenor_years
    return None


def _infer_curve_kind_from_source(source: str) -> str:
    normalized = source.lower()
    if "active" in normalized:
        return "active"
    if "ytm" in normalized:
        return "ytm"
    return "series"
