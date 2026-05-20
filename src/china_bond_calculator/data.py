from __future__ import annotations

import math
import os
import re
import tomllib
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pymysql
import QuantLib as ql

from .conventions import CFETS_CNBD
from .models import (
    BondPosition,
    BondTerms,
    BusinessDayAdjustment,
    CalendarName,
    CouponDayCount,
    ExplicitCashflow,
    PaymentDateMode,
    RateType,
)
from .pricer import ChinaBondPricer


@dataclass(frozen=True)
class DatabaseConfig:
    host: str
    user: str
    password: str
    database: str
    charset: str = "utf8mb4"

    @classmethod
    def from_env(cls) -> "DatabaseConfig":
        host = os.getenv("BOND_DB_HOST")
        user = os.getenv("BOND_DB_USER")
        password = os.getenv("BOND_DB_PASSWORD")
        database = os.getenv("BOND_DB_NAME", "finance")
        if not host or not user or password is None:
            raise RuntimeError("BOND_DB_HOST, BOND_DB_USER and BOND_DB_PASSWORD must be set")
        return cls(host=host, user=user, password=password, database=database)

    @classmethod
    def from_toml(cls, path: str | os.PathLike[str]) -> "DatabaseConfig":
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        db = data.get("database", {})
        host = db.get("host")
        user = db.get("user")
        password = db.get("password")
        database = db.get("database", "finance")
        charset = db.get("charset", "utf8mb4")
        if not host or not user or password is None:
            raise RuntimeError("database.host, database.user and database.password must be set in TOML config")
        return cls(host=host, user=user, password=password, database=database, charset=charset)

    @classmethod
    def from_env_or_file(cls, path: str | os.PathLike[str] | None = None) -> "DatabaseConfig":
        host = os.getenv("BOND_DB_HOST")
        user = os.getenv("BOND_DB_USER")
        password = os.getenv("BOND_DB_PASSWORD")
        if host and user and password is not None:
            return cls.from_env()

        candidate_paths: list[Path] = []
        env_config_path = os.getenv("BOND_DB_CONFIG")
        if env_config_path:
            candidate_paths.append(Path(env_config_path))
        if path is not None:
            candidate_paths.append(Path(path))
        candidate_paths.extend(
            [
                Path.cwd() / "config" / "db.toml",
                Path(__file__).resolve().parents[2] / "config" / "db.toml",
            ]
        )
        seen: set[Path] = set()
        for candidate in candidate_paths:
            resolved = candidate.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            if resolved.exists():
                return cls.from_toml(resolved)
        raise RuntimeError(
            "No database config found. Set BOND_DB_HOST/BOND_DB_USER/BOND_DB_PASSWORD or provide config/db.toml"
        )


@dataclass(frozen=True)
class FeatureSnapshot:
    code: str
    trade_date: date
    coupon_rate_pct: float
    remaining_term_years: float
    issue_date: date
    bond_short_name: str | None = None
    bond_type_cfets: str | None = None
    rate_type: str | None = None
    issuer_name: str | None = None
    trade_market: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PrimaryIssueSnapshot:
    primary_code: str
    bond_short_name: str | None
    bond_type: str | None
    issuer_name: str | None
    issue_start_date: date | None
    pay_date: date | None
    interest_start_date: date | None
    due_date: date | None
    bond_term_years: float | None
    pay_interest_num: int | None
    issue_price: float | None
    par_value: float | None
    coupon_rate_pct: float | None
    rate_type: str | None
    list_place: str | None
    match_score: float
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CiopSnapshot:
    code: str
    trade_date: date
    yield_pct: float
    net_price: float
    modified_duration: float
    convexity: float
    vobp: float
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def yield_decimal(self) -> float:
        return self.yield_pct / 100.0


@dataclass(frozen=True)
class BondSample:
    feature: FeatureSnapshot
    ciop: CiopSnapshot
    terms: BondTerms
    primary_issue: PrimaryIssueSnapshot | None
    inferred_original_tenor_years: float
    frequency_fit_error: float


@dataclass(frozen=True)
class ExplicitCashflowSchedule:
    code: str
    interest_frequency: int | None
    cashflows: tuple[ExplicitCashflow, ...]
    source_table: str = "wind_local_gov_bond_cashflow"


def to_ql_date(value: date) -> ql.Date:
    return ql.Date(value.day, value.month, value.year)


class BondDataRepository:
    def __init__(self, config: DatabaseConfig) -> None:
        self.config = config
        self.pricer = ChinaBondPricer()
        self._explicit_cashflow_cache: dict[str, ExplicitCashflowSchedule | None] = {}
        self._explicit_cashflow_preloaded = False

    def _connect(self):
        return pymysql.connect(
            host=self.config.host,
            user=self.config.user,
            password=self.config.password,
            database=self.config.database,
            charset=self.config.charset,
            cursorclass=pymysql.cursors.DictCursor,
        )

    def fetch_feature_snapshot(self, code: str, trade_date: date | None = None) -> FeatureSnapshot:
        sql = """
            SELECT
                windcode,
                trade_date,
                coupon_rate_pct,
                remaining_term_years,
                issue_date,
                bond_short_name,
                bond_type_cfets,
                rate_type,
                issuer_name,
                trade_market
            FROM ibh_fct_bond_daily_features
            WHERE windcode = %s
              AND coupon_rate_pct IS NOT NULL
        """
        params: list[Any] = [code]
        if trade_date is not None:
            sql += " AND trade_date = %s"
            params.append(trade_date)
        sql += " ORDER BY trade_date DESC LIMIT 1"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                row = cur.fetchone()
        if row is None:
            raise LookupError(f"No feature snapshot found for {code}")
        return FeatureSnapshot(
            code=row["windcode"],
            trade_date=row["trade_date"],
            coupon_rate_pct=float(row["coupon_rate_pct"]),
            remaining_term_years=float(row["remaining_term_years"]),
            issue_date=row["issue_date"],
            bond_short_name=row.get("bond_short_name"),
            bond_type_cfets=row.get("bond_type_cfets"),
            rate_type=row.get("rate_type"),
            issuer_name=row.get("issuer_name"),
            trade_market=row.get("trade_market"),
            raw=row,
        )

    def fetch_ciop_snapshot(self, code: str, trade_date: date | None = None) -> CiopSnapshot:
        sql = """
            SELECT
                code,
                date,
                YIELD_CNBD,
                NET_CNBD,
                MODIDURA_CNBD,
                CNVXTY_CNBD,
                VOBP_CNBD
            FROM ciop
            WHERE code = %s
        """
        params: list[Any] = [code]
        if trade_date is not None:
            sql += " AND date = %s"
            params.append(trade_date)
        sql += " ORDER BY date DESC LIMIT 1"
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                row = cur.fetchone()
        if row is None:
            raise LookupError(f"No ciop snapshot found for {code}")
        return CiopSnapshot(
            code=row["code"],
            trade_date=row["date"],
            yield_pct=float(row["YIELD_CNBD"]),
            net_price=float(row["NET_CNBD"]),
            modified_duration=float(row["MODIDURA_CNBD"]),
            convexity=float(row["CNVXTY_CNBD"]),
            vobp=float(row["VOBP_CNBD"]),
            raw=row,
        )

    def pick_joined_sample(self, code: str | None = None, trade_date: date | None = None) -> tuple[FeatureSnapshot, CiopSnapshot]:
        if code is not None:
            feature = self.fetch_feature_snapshot(code, trade_date=trade_date)
            ciop_trade_date = feature.trade_date if trade_date is None else trade_date
            ciop = self.fetch_ciop_snapshot(code, trade_date=ciop_trade_date)
            return feature, ciop

        sql = """
            SELECT
                f.windcode AS code,
                f.trade_date
            FROM ibh_fct_bond_daily_features f
            JOIN ciop c
              ON c.code = f.windcode
             AND c.date = f.trade_date
            WHERE f.coupon_rate_pct IS NOT NULL
            ORDER BY f.trade_date DESC, ABS(c.NET_CNBD - 100.0)
            LIMIT 1
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                row = cur.fetchone()
        if row is None:
            raise LookupError("No joined sample available from ibh_fct_bond_daily_features and ciop")
        feature = self.fetch_feature_snapshot(row["code"], trade_date=row["trade_date"])
        ciop = self.fetch_ciop_snapshot(row["code"], trade_date=row["trade_date"])
        return feature, ciop

    def build_sample(self, code: str | None = None, trade_date: date | None = None) -> BondSample:
        feature, ciop = self.pick_joined_sample(code=code, trade_date=trade_date)
        terms, primary_issue, original_tenor, fit_error = self.build_terms_from_snapshots(feature=feature, ciop=ciop)
        return BondSample(
            feature=feature,
            ciop=ciop,
            terms=terms,
            primary_issue=primary_issue,
            inferred_original_tenor_years=original_tenor,
            frequency_fit_error=fit_error,
        )

    def build_positions(
        self,
        holdings: dict[str, float],
        trade_date: date,
    ) -> list[BondPosition]:
        positions: list[BondPosition] = []
        for code, face_amount in holdings.items():
            sample = self.build_sample(code=code, trade_date=trade_date)
            positions.append(
                BondPosition(
                    terms=sample.terms,
                    face_amount=face_amount,
                    base_ytm=sample.ciop.yield_decimal,
                    position_id=code,
                    metadata={
                        "trade_date": trade_date.isoformat(),
                        "ciop_net_price": sample.ciop.net_price,
                        "primary_issue_code": sample.primary_issue.primary_code if sample.primary_issue else None,
                    },
                )
            )
        return positions

    def build_positions_from_rows(
        self,
        rows: list[dict[str, Any]],
        trade_date: date,
    ) -> list[BondPosition]:
        positions: list[BondPosition] = []
        for row in rows:
            code = str(row["code"]).strip()
            face_amount = float(row["face_amount"])
            metadata = {key: value for key, value in row.items() if key not in {"code", "face_amount"}}
            sample = self.build_sample(code=code, trade_date=trade_date)
            positions.append(
                BondPosition(
                    terms=sample.terms,
                    face_amount=face_amount,
                    base_ytm=sample.ciop.yield_decimal,
                    position_id=str(row.get("position_id") or code),
                    metadata={
                        "trade_date": trade_date.isoformat(),
                        "ciop_net_price": sample.ciop.net_price,
                        "primary_issue_code": sample.primary_issue.primary_code if sample.primary_issue else None,
                        **metadata,
                    },
                )
            )
        return positions

    def build_terms_from_snapshots(
        self,
        feature: FeatureSnapshot,
        ciop: CiopSnapshot,
        *,
        primary_issue: PrimaryIssueSnapshot | None = None,
        inferred_maturity_date: date | None = None,
        inferred_original_tenor_years: float | None = None,
    ) -> tuple[BondTerms, PrimaryIssueSnapshot | None, float, float]:
        maturity_date = inferred_maturity_date
        original_tenor = inferred_original_tenor_years
        if maturity_date is None or original_tenor is None:
            maturity_date, original_tenor = self.infer_maturity_date(feature)
        if primary_issue is None:
            primary_issue = self.lookup_primary_issue(feature, maturity_date, original_tenor)

        rate_type = self.infer_rate_type(feature, primary_issue)
        explicit_schedule = self.lookup_explicit_cashflow_schedule(feature.code)
        preferred_frequency = None
        if explicit_schedule and explicit_schedule.interest_frequency in {1, 2, 4, 12}:
            preferred_frequency = explicit_schedule.interest_frequency
        elif primary_issue and primary_issue.pay_interest_num:
            preferred_frequency = primary_issue.pay_interest_num

        if rate_type == RateType.ZERO:
            coupon_frequency, fit_error = 0, 0.0
        elif explicit_schedule and explicit_schedule.interest_frequency in {1, 2, 4, 12}:
            coupon_frequency, fit_error = explicit_schedule.interest_frequency, 0.0
        else:
            coupon_frequency, fit_error = self.infer_coupon_frequency(
                feature=feature,
                ciop=ciop,
                maturity_date=primary_issue.due_date if primary_issue and primary_issue.due_date else maturity_date,
                preferred_frequency=preferred_frequency,
            )

        is_interbank_market = feature.code.upper().endswith(".IB")
        terms = BondTerms(
            code=feature.code,
            name=feature.bond_short_name,
            issue_date=primary_issue.interest_start_date if primary_issue and primary_issue.interest_start_date else feature.issue_date,
            maturity_date=primary_issue.due_date if primary_issue and primary_issue.due_date else maturity_date,
            coupon_rate=feature.coupon_rate_pct / 100.0,
            coupon_frequency=coupon_frequency,
            face_amount=primary_issue.par_value if primary_issue and primary_issue.par_value else 100.0,
            rate_type=rate_type,
            settlement_lag=1 if is_interbank_market else 0,
            day_count=CouponDayCount.ACTUAL_ACTUAL,
            business_day_adjustment=BusinessDayAdjustment.FOLLOWING if is_interbank_market else BusinessDayAdjustment.UNADJUSTED,
            calendar=CalendarName.CHINA_IB if is_interbank_market else CalendarName.NONE,
            payment_date_mode=PaymentDateMode.EXPECTED,
            explicit_cashflows=explicit_schedule.cashflows if explicit_schedule else (),
            market=feature.trade_market,
            issuer_name=feature.issuer_name if feature.issuer_name else (primary_issue.issuer_name if primary_issue else None),
            bond_type=feature.bond_type_cfets if feature.bond_type_cfets else (primary_issue.bond_type if primary_issue else None),
            issue_code=primary_issue.primary_code if primary_issue else feature.code,
            issue_price=primary_issue.issue_price if primary_issue else None,
            original_tenor_years=primary_issue.bond_term_years if primary_issue and primary_issue.bond_term_years else original_tenor,
            source_table=explicit_schedule.source_table if explicit_schedule else ("wind_bond_issue_primary" if primary_issue else "ibh_fct_bond_daily_features"),
            metadata={
                "source": "ibh_fct_bond_daily_features",
                "trade_date": feature.trade_date.isoformat(),
                "inferred_original_tenor_years": original_tenor,
                "frequency_fit_error": fit_error,
                "bond_type_cfets": feature.bond_type_cfets,
                "trade_market": feature.trade_market,
                "primary_issue_code": primary_issue.primary_code if primary_issue else None,
                "primary_match_score": primary_issue.match_score if primary_issue else None,
                "explicit_cashflow_count": len(explicit_schedule.cashflows) if explicit_schedule else 0,
                "explicit_cashflow_source": explicit_schedule.source_table if explicit_schedule else None,
            },
        )
        return terms, primary_issue, original_tenor, fit_error

    def preload_explicit_cashflow_schedules(self) -> None:
        if self._explicit_cashflow_preloaded:
            return
        sql = """
            SELECT
                wind_code,
                cashflow_date,
                SUM(COALESCE(payable_interest, 0)) AS payable_interest,
                SUM(COALESCE(payable_principal, 0)) AS payable_principal,
                SUM(COALESCE(cash_flow, 0)) AS cash_flow,
                MAX(interest_frequency) AS interest_frequency
            FROM wind_local_gov_bond_cashflow
            GROUP BY wind_code, cashflow_date
            ORDER BY wind_code, cashflow_date
        """
        schedules: dict[str, dict[str, Any]] = {}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql)
                for row in cur.fetchall():
                    schedule = schedules.setdefault(
                        row["wind_code"],
                        {
                            "interest_frequency": int(row["interest_frequency"]) if row["interest_frequency"] is not None else None,
                            "cashflows": [],
                        },
                    )
                    schedule["cashflows"].append(
                        ExplicitCashflow(
                            payment_date=row["cashflow_date"],
                            amount=float(row["cash_flow"] or 0.0),
                            interest_amount=float(row["payable_interest"] or 0.0),
                            principal_amount=float(row["payable_principal"] or 0.0),
                        )
                    )
        for code, row in schedules.items():
            self._explicit_cashflow_cache[code] = ExplicitCashflowSchedule(
                code=code,
                interest_frequency=row["interest_frequency"],
                cashflows=tuple(row["cashflows"]),
            )
        self._explicit_cashflow_preloaded = True

    def lookup_explicit_cashflow_schedule(self, code: str) -> ExplicitCashflowSchedule | None:
        if code in self._explicit_cashflow_cache:
            return self._explicit_cashflow_cache[code]

        sql = """
            SELECT
                wind_code,
                cashflow_date,
                SUM(COALESCE(payable_interest, 0)) AS payable_interest,
                SUM(COALESCE(payable_principal, 0)) AS payable_principal,
                SUM(COALESCE(cash_flow, 0)) AS cash_flow,
                MAX(interest_frequency) AS interest_frequency
            FROM wind_local_gov_bond_cashflow
            WHERE wind_code = %s
            GROUP BY wind_code, cashflow_date
            ORDER BY cashflow_date
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, [code])
                rows = list(cur.fetchall())
        if not rows:
            self._explicit_cashflow_cache[code] = None
            return None

        schedule = ExplicitCashflowSchedule(
            code=code,
            interest_frequency=int(rows[0]["interest_frequency"]) if rows[0]["interest_frequency"] is not None else None,
            cashflows=tuple(
                ExplicitCashflow(
                    payment_date=row["cashflow_date"],
                    amount=float(row["cash_flow"] or 0.0),
                    interest_amount=float(row["payable_interest"] or 0.0),
                    principal_amount=float(row["payable_principal"] or 0.0),
                )
                for row in rows
            ),
        )
        self._explicit_cashflow_cache[code] = schedule
        return schedule

    def infer_rate_type(
        self,
        feature: FeatureSnapshot,
        primary_issue: PrimaryIssueSnapshot | None,
    ) -> RateType:
        text_candidates = [
            feature.rate_type,
            feature.bond_short_name,
            primary_issue.rate_type if primary_issue else None,
            primary_issue.bond_short_name if primary_issue else None,
        ]
        if any(self._contains_token(value, ("贴现", "零息")) for value in text_candidates):
            return RateType.ZERO
        if feature.coupon_rate_pct == 0.0:
            return RateType.ZERO
        if primary_issue is None:
            return RateType.FIXED

        par_value = primary_issue.par_value if primary_issue.par_value is not None else 100.0
        if (
            primary_issue.bond_term_years is not None
            and primary_issue.bond_term_years < 1.0
            and primary_issue.issue_price is not None
            and primary_issue.issue_price < par_value - 1e-8
            and primary_issue.pay_interest_num in {None, 0}
        ):
            return RateType.ZERO
        return RateType.FIXED

    def infer_coupon_frequency(
        self,
        feature: FeatureSnapshot,
        ciop: CiopSnapshot,
        maturity_date: date,
        preferred_frequency: int | None = None,
    ) -> tuple[int, float]:
        if feature.coupon_rate_pct == 0.0:
            return 0, 0.0

        candidates = [preferred_frequency] if preferred_frequency in {1, 2, 4, 12} else []
        for default_frequency in [1, 2, 4]:
            if default_frequency not in candidates:
                candidates.append(default_frequency)

        best_frequency = candidates[0]
        best_error = math.inf
        for frequency in candidates:
            terms = BondTerms(
                code=feature.code,
                name=feature.bond_short_name,
                issue_date=feature.issue_date,
                maturity_date=maturity_date,
                coupon_rate=feature.coupon_rate_pct / 100.0,
                coupon_frequency=frequency,
                rate_type=RateType.FIXED,
                metadata={"inference_only": True},
            )
            clean_price = self.pricer.clean_price_from_ytm(
                terms=terms,
                ytm=ciop.yield_decimal,
                settlement_date=feature.trade_date,
                convention=CFETS_CNBD,
            )
            error = abs(clean_price - ciop.net_price)
            if error < best_error:
                best_frequency = frequency
                best_error = error
        return best_frequency, best_error

    def lookup_primary_issue(
        self,
        feature: FeatureSnapshot,
        inferred_maturity_date: date,
        inferred_original_tenor_years: float,
    ) -> PrimaryIssueSnapshot | None:
        exact_rows = self._fetch_primary_issue_rows("windcode = %s", [feature.code])
        exact_candidate = self._select_primary_candidate(
            rows=exact_rows,
            feature=feature,
            inferred_maturity_date=inferred_maturity_date,
            inferred_original_tenor_years=inferred_original_tenor_years,
            max_match_score=None,
        )
        if exact_candidate is not None:
            return exact_candidate

        code_root = self._extract_code_root(feature.code)
        if code_root is not None:
            root_rows = self._fetch_primary_issue_rows(
                "LEFT(windcode, 6) = %s",
                [code_root],
            )
            root_candidate = self._select_primary_candidate(
                rows=root_rows,
                feature=feature,
                inferred_maturity_date=inferred_maturity_date,
                inferred_original_tenor_years=inferred_original_tenor_years,
                max_match_score=2.75,
            )
            if root_candidate is not None and self._name_penalty(feature.bond_short_name, root_candidate.bond_short_name) <= 0.25:
                return root_candidate

        issue_window_start = feature.issue_date - timedelta(days=45)
        issue_window_end = feature.issue_date + timedelta(days=45)
        maturity_window_start = inferred_maturity_date - timedelta(days=60)
        maturity_window_end = inferred_maturity_date + timedelta(days=60)
        window_rows = self._fetch_primary_issue_rows(
            """
            intereststartdate BETWEEN %s AND %s
              AND duedate BETWEEN %s AND %s
            """,
            [issue_window_start, issue_window_end, maturity_window_start, maturity_window_end],
        )
        return self._select_primary_candidate(
            rows=window_rows,
            feature=feature,
            inferred_maturity_date=inferred_maturity_date,
            inferred_original_tenor_years=inferred_original_tenor_years,
            max_match_score=2.25,
        )

    def infer_maturity_date(self, feature: FeatureSnapshot) -> tuple[date, float]:
        age_years = (feature.trade_date - feature.issue_date).days / 365.2425
        original_term_years = feature.remaining_term_years + age_years
        snapped_tenor = self._snap_standard_tenor(original_term_years)
        if snapped_tenor is not None:
            snapped_maturity = self._add_standard_tenor(feature.issue_date, snapped_tenor)
            if snapped_maturity > feature.trade_date:
                return snapped_maturity, snapped_tenor
        remaining_days = int(round(feature.remaining_term_years * 365.2425))
        return feature.trade_date + timedelta(days=remaining_days), original_term_years

    @staticmethod
    def _score_primary_candidate(
        feature: FeatureSnapshot,
        candidate_code: str,
        candidate_name: str | None,
        inferred_maturity_date: date,
        inferred_original_tenor_years: float,
        interest_start_date: date | None,
        due_date: date | None,
        bond_term_years: float | None,
    ) -> float:
        score = 0.0
        feature_root = BondDataRepository._extract_code_root(feature.code)
        candidate_root = BondDataRepository._extract_code_root(candidate_code)
        if feature_root and candidate_root and feature_root != candidate_root:
            score += 6.0
        score += BondDataRepository._name_penalty(feature.bond_short_name, candidate_name)
        if interest_start_date is None:
            score += 10.0
        else:
            score += abs((interest_start_date - feature.issue_date).days) / 7.0
        if due_date is None:
            score += 10.0
        else:
            score += abs((due_date - inferred_maturity_date).days) / 14.0
        if bond_term_years is None:
            score += 2.0
        else:
            score += abs(bond_term_years - inferred_original_tenor_years) / 0.25
        return score

    def _fetch_primary_issue_rows(self, where_clause: str, params: list[Any]) -> list[dict[str, Any]]:
        sql = f"""
            SELECT
                windcode,
                bondshortname,
                bond_type,
                issuername,
                issuesartdate,
                paydate,
                intereststartdate,
                duedate,
                bondterm,
                payinterestnum,
                issueprice,
                parvalue,
                COALESCE(weightedrate, incomeratio) AS coupon_rate_pct,
                ratetype,
                listplace
            FROM wind_bond_issue_primary
            WHERE {where_clause}
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return list(cur.fetchall())

    def _select_primary_candidate(
        self,
        rows: list[dict[str, Any]],
        feature: FeatureSnapshot,
        inferred_maturity_date: date,
        inferred_original_tenor_years: float,
        max_match_score: float | None,
    ) -> PrimaryIssueSnapshot | None:
        best_candidate: PrimaryIssueSnapshot | None = None
        for row in rows:
            candidate = self._build_primary_issue_snapshot(
                row=row,
                feature=feature,
                inferred_maturity_date=inferred_maturity_date,
                inferred_original_tenor_years=inferred_original_tenor_years,
            )
            if best_candidate is None or candidate.match_score < best_candidate.match_score:
                best_candidate = candidate
        if best_candidate is None:
            return None
        if max_match_score is not None and best_candidate.match_score > max_match_score:
            return None
        return best_candidate

    def _build_primary_issue_snapshot(
        self,
        row: dict[str, Any],
        feature: FeatureSnapshot,
        inferred_maturity_date: date,
        inferred_original_tenor_years: float,
    ) -> PrimaryIssueSnapshot:
        coupon_rate_pct = float(row["coupon_rate_pct"]) if row["coupon_rate_pct"] is not None else None
        bond_term_years = float(row["bondterm"]) if row["bondterm"] is not None else None
        pay_interest_num = int(float(row["payinterestnum"])) if row["payinterestnum"] is not None else None
        interest_start_date = row["intereststartdate"]
        due_date = row["duedate"]
        match_score = self._score_primary_candidate(
            feature=feature,
            candidate_code=row["windcode"],
            candidate_name=row.get("bondshortname"),
            inferred_maturity_date=inferred_maturity_date,
            inferred_original_tenor_years=inferred_original_tenor_years,
            interest_start_date=interest_start_date,
            due_date=due_date,
            bond_term_years=bond_term_years,
        )
        return PrimaryIssueSnapshot(
            primary_code=row["windcode"],
            bond_short_name=row.get("bondshortname"),
            bond_type=row.get("bond_type"),
            issuer_name=row.get("issuername"),
            issue_start_date=row.get("issuesartdate"),
            pay_date=row.get("paydate"),
            interest_start_date=interest_start_date,
            due_date=due_date,
            bond_term_years=bond_term_years,
            pay_interest_num=pay_interest_num,
            issue_price=float(row["issueprice"]) if row["issueprice"] is not None else None,
            par_value=float(row["parvalue"]) if row["parvalue"] is not None else None,
            coupon_rate_pct=coupon_rate_pct,
            rate_type=row.get("ratetype"),
            list_place=row.get("listplace"),
            match_score=match_score,
            raw=row,
        )

    @staticmethod
    def _extract_code_root(code: str | None) -> str | None:
        if not code:
            return None
        match = re.match(r"(\d{6})", code)
        return match.group(1) if match else None

    @staticmethod
    def _normalize_bond_name(name: str | None) -> str | None:
        if not name:
            return None
        normalized = name.strip().replace("（", "(").replace("）", ")")
        normalized = re.sub(r"\s+", "", normalized)
        normalized = re.sub(r"\(.*?\)", "", normalized)
        return normalized or None

    @classmethod
    def _name_penalty(cls, left: str | None, right: str | None) -> float:
        normalized_left = cls._normalize_bond_name(left)
        normalized_right = cls._normalize_bond_name(right)
        if not normalized_left or not normalized_right:
            return 0.5
        if normalized_left == normalized_right:
            return 0.0
        if normalized_left in normalized_right or normalized_right in normalized_left:
            return 0.25
        return 4.0

    @staticmethod
    def _contains_token(value: str | None, tokens: tuple[str, ...]) -> bool:
        if not value:
            return False
        return any(token in value for token in tokens)

    @staticmethod
    def _snap_standard_tenor(original_term_years: float) -> float | None:
        standard_tenors = [0.25, 0.5, 0.75, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 15.0, 20.0, 30.0, 40.0, 50.0]
        candidate = min(standard_tenors, key=lambda tenor: abs(tenor - original_term_years))
        return candidate if abs(candidate - original_term_years) <= 0.25 else None

    @staticmethod
    def _add_standard_tenor(start: date, tenor_years: float) -> date:
        if tenor_years in {0.25, 0.5, 0.75}:
            months_map = {0.25: 3, 0.5: 6, 0.75: 9}
            ql_date = to_ql_date(start) + ql.Period(months_map[tenor_years], ql.Months)
            return date(ql_date.year(), ql_date.month(), ql_date.dayOfMonth())
        ql_date = to_ql_date(start) + ql.Period(int(round(tenor_years)), ql.Years)
        return date(ql_date.year(), ql_date.month(), ql_date.dayOfMonth())
