from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date
from typing import Any

import pymysql

from ..curve import CurveNode, InterpolationMethod, ZeroCurve
from ..data import DatabaseConfig


@dataclass(frozen=True)
class CurvePoint:
    source: str
    obs_time: date
    tenor_label: str | None
    tenor_years: float
    value_pct: float
    curve_family: str | None
    curve_kind: str | None
    wind_code: str


@dataclass(frozen=True)
class CurveSnapshot:
    source: str
    curve_date: date
    points: tuple[CurvePoint, ...]

    def interpolate_value_pct(self, tenor_years: float) -> tuple[float, bool]:
        return interpolate_curve_value_pct(self.points, tenor_years)

    def to_zero_curve(self, interpolation: InterpolationMethod = InterpolationMethod.LINEAR) -> ZeroCurve:
        nodes = [CurveNode(tenor_years=point.tenor_years, zero_rate=point.value_pct / 100.0) for point in self.points]
        return ZeroCurve(nodes=nodes, interpolation=interpolation)

    def filter_points(
        self,
        *,
        curve_kind: str | None = None,
        min_tenor_years: float | None = None,
        max_tenor_years: float | None = None,
    ) -> "CurveSnapshot":
        filtered = [
            point
            for point in self.points
            if (curve_kind is None or point.curve_kind == curve_kind)
            and (min_tenor_years is None or point.tenor_years >= min_tenor_years)
            and (max_tenor_years is None or point.tenor_years <= max_tenor_years)
        ]
        if len(filtered) < 2:
            raise ValueError("Filtered curve snapshot must retain at least two points")
        return CurveSnapshot(source=self.source, curve_date=self.curve_date, points=tuple(filtered))


def interpolate_curve_value_pct(points: tuple[CurvePoint, ...] | list[CurvePoint], tenor_years: float) -> tuple[float, bool]:
    if len(points) < 2:
        raise ValueError("At least two curve points are required for interpolation")

    ordered = sorted(points, key=lambda point: point.tenor_years)
    if tenor_years <= ordered[0].tenor_years:
        return ordered[0].value_pct, True
    if tenor_years >= ordered[-1].tenor_years:
        return ordered[-1].value_pct, True

    for left, right in zip(ordered, ordered[1:], strict=True):
        if left.tenor_years <= tenor_years <= right.tenor_years:
            if tenor_years == left.tenor_years:
                return left.value_pct, False
            if tenor_years == right.tenor_years:
                return right.value_pct, False
            weight = (tenor_years - left.tenor_years) / (right.tenor_years - left.tenor_years)
            return left.value_pct + weight * (right.value_pct - left.value_pct), False
    raise RuntimeError("Interpolation bracket not found")


class CurveStore:
    def __init__(self, snapshots: dict[str, dict[date, CurveSnapshot]]) -> None:
        self._snapshots = snapshots
        self._dates = {
            source: sorted(source_snapshots.keys())
            for source, source_snapshots in snapshots.items()
        }

    def resolve_snapshot(self, source: str, as_of_date: date) -> CurveSnapshot | None:
        dates = self._dates.get(source)
        if not dates:
            return None
        index = bisect_right(dates, as_of_date) - 1
        if index < 0:
            return None
        resolved_date = dates[index]
        return self._snapshots[source][resolved_date]


class WindCurveRepository:
    def __init__(self, config: DatabaseConfig) -> None:
        self.config = config

    def _connect(self):
        return pymysql.connect(
            host=self.config.host,
            user=self.config.user,
            password=self.config.password,
            database=self.config.database,
            charset=self.config.charset,
            cursorclass=pymysql.cursors.DictCursor,
        )

    def load_curve_store(
        self,
        *,
        sources: list[str],
        start_date: date,
        end_date: date,
        field_name: str = "close",
    ) -> CurveStore:
        if not sources:
            raise ValueError("sources must not be empty")

        placeholders = ",".join(["%s"] * len(sources))
        sql = f"""
            SELECT
                v.source,
                v.obs_time,
                v.wind_code,
                c.tenor_label,
                c.tenor_years,
                c.curve_family,
                c.curve_kind,
                v.value_num
            FROM wind_time_series_values v
            JOIN wind_time_series_catalog c
              ON c.source = v.source
             AND c.wind_code = v.wind_code
            WHERE v.source IN ({placeholders})
              AND v.field_name = %s
              AND v.obs_time BETWEEN %s AND %s
              AND v.value_num IS NOT NULL
              AND c.tenor_years IS NOT NULL
            ORDER BY v.source, v.obs_time, c.tenor_years, v.wind_code
        """
        params: list[Any] = [*sources, field_name, start_date, end_date]

        snapshots: dict[str, dict[date, list[CurvePoint]]] = {}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                for row in cur.fetchall():
                    snapshots.setdefault(row["source"], {}).setdefault(row["obs_time"], []).append(
                        CurvePoint(
                            source=row["source"],
                            obs_time=row["obs_time"],
                            tenor_label=row["tenor_label"],
                            tenor_years=float(row["tenor_years"]),
                            value_pct=float(row["value_num"]),
                            curve_family=row["curve_family"],
                            curve_kind=row["curve_kind"],
                            wind_code=row["wind_code"],
                        )
                    )

        finalized = {
            source: {
                curve_date: CurveSnapshot(
                    source=source,
                    curve_date=curve_date,
                    points=tuple(points),
                )
                for curve_date, points in source_snapshots.items()
            }
            for source, source_snapshots in snapshots.items()
        }
        return CurveStore(finalized)
