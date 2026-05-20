import argparse
import json
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from threading import Lock
from typing import Any

import pymysql
import requests
import urllib3

from china_bond_calculator.data import DatabaseConfig


DEFAULT_WBOX_LOG_DIR = Path(r"C:\Wind\Wind.NET.Client\WindNET\log\wbox")
DEFAULT_API_BASE = "https://114.80.154.45/Wind.BondData.Web/api/cashflow/get_cashflow"
DEFAULT_REFERER_BASE = (
    "https://114.80.154.45/Wind.BondData.Web/Debentures/cashFlow.html?Version=2&BondCode="
)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS wind_local_gov_bond_cashflow (
    wind_code VARCHAR(32) NOT NULL,
    sec_name VARCHAR(128) NULL,
    carry_date DATE NULL,
    maturity_date DATE NULL,
    term_years DECIMAL(10,4) NULL,
    interest_frequency INT NULL,
    repayment_method VARCHAR(255) NULL,
    clause VARCHAR(255) NULL,
    clause_item VARCHAR(255) NULL,
    prepayment_date DATE NULL,
    prepay_portion DECIMAL(20,8) NULL,
    prepay_method VARCHAR(255) NULL,
    cashflow_date DATE NOT NULL,
    payable_interest DECIMAL(20,8) NULL,
    payable_principal DECIMAL(20,8) NULL,
    cash_flow DECIMAL(20,8) NULL,
    cash_type VARCHAR(64) NOT NULL DEFAULT '',
    coupon_rate DECIMAL(20,8) NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'WindBondDataWeb',
    fetched_at DATETIME NOT NULL,
    PRIMARY KEY (wind_code, cashflow_date, cash_type)
) CHARACTER SET utf8mb4
"""


UPSERT_SQL = """
INSERT INTO wind_local_gov_bond_cashflow (
    wind_code,
    sec_name,
    carry_date,
    maturity_date,
    term_years,
    interest_frequency,
    repayment_method,
    clause,
    clause_item,
    prepayment_date,
    prepay_portion,
    prepay_method,
    cashflow_date,
    payable_interest,
    payable_principal,
    cash_flow,
    cash_type,
    coupon_rate,
    source,
    fetched_at
) VALUES (
    %(wind_code)s,
    %(sec_name)s,
    %(carry_date)s,
    %(maturity_date)s,
    %(term_years)s,
    %(interest_frequency)s,
    %(repayment_method)s,
    %(clause)s,
    %(clause_item)s,
    %(prepayment_date)s,
    %(prepay_portion)s,
    %(prepay_method)s,
    %(cashflow_date)s,
    %(payable_interest)s,
    %(payable_principal)s,
    %(cash_flow)s,
    %(cash_type)s,
    %(coupon_rate)s,
    %(source)s,
    %(fetched_at)s
)
ON DUPLICATE KEY UPDATE
    sec_name = VALUES(sec_name),
    carry_date = VALUES(carry_date),
    maturity_date = VALUES(maturity_date),
    term_years = VALUES(term_years),
    interest_frequency = VALUES(interest_frequency),
    repayment_method = VALUES(repayment_method),
    clause = VALUES(clause),
    clause_item = VALUES(clause_item),
    prepayment_date = VALUES(prepayment_date),
    prepay_portion = VALUES(prepay_portion),
    prepay_method = VALUES(prepay_method),
    payable_interest = VALUES(payable_interest),
    payable_principal = VALUES(payable_principal),
    cash_flow = VALUES(cash_flow),
    coupon_rate = VALUES(coupon_rate),
    fetched_at = VALUES(fetched_at)
"""


TARGET_SQL = """
SELECT DISTINCT
    d.trade_code AS wind_code,
    b.SEC_NAME AS sec_name,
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
FROM local_gov_bond_basic_info b
JOIN (
    SELECT DISTINCT
        `交易代码` AS trade_code,
        `债券简称` AS sec_name
    FROM cfets_daily
    WHERE `债券类型` = '地方政府债'
      AND `交易代码` LIKE '%%.IB'
) d
    ON b.SEC_NAME = d.sec_name
WHERE (
    COALESCE(b.CLAUSE, '') LIKE '%%提前偿还%%'
    OR COALESCE(b.CLAUSEITEM, '') LIKE '%%提前偿还%%'
    OR COALESCE(b.REPAYMENTMETHOD, '') LIKE '%%提前%%'
    OR COALESCE(b.PREPAYMETHOD, '') LIKE '%%提前%%'
)
ORDER BY d.trade_code
"""


SUMMARY_SQL = """
SELECT
    COUNT(*) AS total_bonds,
    SUM(CASE WHEN COALESCE(CLAUSE, '') <> '' THEN 1 ELSE 0 END) AS clause_nonempty,
    SUM(
        CASE WHEN
            COALESCE(CLAUSE, '') LIKE '%%提前偿还%%'
            OR COALESCE(CLAUSEITEM, '') LIKE '%%提前偿还%%'
            OR COALESCE(REPAYMENTMETHOD, '') LIKE '%%提前%%'
            OR COALESCE(PREPAYMETHOD, '') LIKE '%%提前%%'
        THEN 1 ELSE 0 END
    ) AS early_prepay_bonds
FROM local_gov_bond_basic_info
"""


@dataclass(frozen=True)
class TargetBond:
    wind_code: str
    sec_name: str
    carry_date: date | None
    maturity_date: date | None
    term_years: Decimal | None
    interest_frequency: int | None
    repayment_method: str | None
    clause: str | None
    clause_item: str | None
    prepayment_date: date | None
    prepay_portion: Decimal | None
    prepay_method: str | None


class SessionIdProvider:
    def __init__(self, log_dir: Path, session_id: str | None = None) -> None:
        self._log_dir = log_dir
        self._session_id = session_id
        self._lock = Lock()

    def get(self) -> str:
        with self._lock:
            if not self._session_id:
                self._session_id = self._extract_from_logs()
            return self._session_id

    def refresh(self) -> str:
        with self._lock:
            self._session_id = self._extract_from_logs()
            return self._session_id

    def _extract_from_logs(self) -> str:
        candidates = sorted(
            self._log_dir.glob("WBox_*.log"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        patterns = [
            re.compile(r'"SessionId":"([0-9a-f]{32})"'),
            re.compile(r'"windSessionId":"([0-9a-f]{32})"'),
        ]
        for path in candidates:
            text = path.read_text(encoding="utf-8", errors="ignore")
            for pattern in patterns:
                matches = pattern.findall(text)
                if matches:
                    return matches[-1]
        raise RuntimeError(f"No SessionId found under {self._log_dir}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db-config", help="Optional TOML config path, defaults to config/db.toml if present")
    parser.add_argument("--host")
    parser.add_argument("--user")
    parser.add_argument("--password")
    parser.add_argument("--database", default="finance")
    parser.add_argument("--workers", type=int, default=28)
    parser.add_argument("--page-size", type=int, default=500)
    parser.add_argument("--insert-batch-size", type=int, default=5000)
    parser.add_argument("--max-retries", type=int, default=6)
    parser.add_argument("--backoff-seconds", type=float, default=1.5)
    parser.add_argument("--skip-loaded", action="store_true")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--session-id")
    parser.add_argument("--log-dir", type=Path, default=DEFAULT_WBOX_LOG_DIR)
    parser.add_argument(
        "--report-path",
        type=Path,
        default=Path("artifacts") / "wind_local_gov_cashflow_load_report.json",
    )
    return parser.parse_args()


def db_connect(args: argparse.Namespace) -> pymysql.connections.Connection:
    if args.db_config or not (args.host and args.user and args.password):
        config = DatabaseConfig.from_env_or_file(args.db_config)
    else:
        config = DatabaseConfig(host=args.host, user=args.user, password=args.password, database=args.database)
    return pymysql.connect(
        host=config.host,
        user=config.user,
        password=config.password,
        database=config.database,
        charset=config.charset,
        autocommit=False,
    )


def normalize_date(value: Any) -> date | None:
    if value in (None, "", "1899-12-30"):
        return None
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date) and value == date(1899, 12, 30):
        return None
    return value


def normalize_decimal(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def create_table(conn: pymysql.connections.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(CREATE_TABLE_SQL)
    conn.commit()


def load_summary(conn: pymysql.connections.Connection) -> dict[str, int]:
    with conn.cursor(pymysql.cursors.DictCursor) as cur:
        cur.execute(SUMMARY_SQL)
        row = cur.fetchone() or {}
    return {k: int(v or 0) for k, v in row.items()}


def load_targets(conn: pymysql.connections.Connection, limit: int | None) -> list[TargetBond]:
    sql = TARGET_SQL
    if limit:
        sql += f"\nLIMIT {int(limit)}"
    with conn.cursor(pymysql.cursors.DictCursor) as cur:
        cur.execute(sql)
        rows = cur.fetchall()
    targets = []
    for row in rows:
        targets.append(
            TargetBond(
                wind_code=row["wind_code"],
                sec_name=row["sec_name"],
                carry_date=normalize_date(row["carry_date"]),
                maturity_date=normalize_date(row["maturity_date"]),
                term_years=normalize_decimal(row["term_years"]),
                interest_frequency=int(row["interest_frequency"])
                if row["interest_frequency"] is not None
                else None,
                repayment_method=row["repayment_method"],
                clause=row["clause"],
                clause_item=row["clause_item"],
                prepayment_date=normalize_date(row["prepayment_date"]),
                prepay_portion=normalize_decimal(row["prepay_portion"]),
                prepay_method=row["prepay_method"],
            )
        )
    return targets


def filter_unloaded_targets(
    conn: pymysql.connections.Connection,
    targets: list[TargetBond],
) -> list[TargetBond]:
    if not targets:
        return targets
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT wind_code FROM wind_local_gov_bond_cashflow")
        loaded_codes = {row[0] for row in cur.fetchall()}
    return [target for target in targets if target.wind_code not in loaded_codes]


def parse_cashflow_payload(content: bytes) -> tuple[list[dict[str, Any]], int]:
    payload = json.loads(content.decode("gb18030"))
    data = json.loads(payload.get("Data") or "[]")
    page = payload.get("Page") or {}
    records = int(page.get("Records") or len(data))
    return data, records


def fetch_cashflows_for_bond(
    target: TargetBond,
    session_provider: SessionIdProvider,
    page_size: int,
    max_retries: int,
    backoff_seconds: float,
) -> list[dict[str, Any]]:
    all_rows: list[dict[str, Any]] = []
    page_no = 1
    expected_records: int | None = None
    while True:
        last_error: Exception | None = None
        for attempt in range(max_retries):
            session_id = session_provider.get()
            headers = {
                "windsessionid": session_id,
                "Referer": f"{DEFAULT_REFERER_BASE}{target.wind_code}",
                "Origin": "https://114.80.154.45",
                "X-Requested-With": "XMLHttpRequest",
                "User-Agent": "Mozilla/5.0",
            }
            try:
                response = requests.post(
                    DEFAULT_API_BASE,
                    params={
                        "r": f"{random.random():.16f}",
                        "lan": "zh",
                        "windCode": target.wind_code,
                        "pageNo": page_no,
                        "pageSize": page_size,
                    },
                    headers=headers,
                    timeout=20,
                    verify=False,
                )
                if response.status_code in (401, 403, 429):
                    session_provider.refresh()
                    time.sleep(backoff_seconds * (attempt + 1))
                    response.raise_for_status()
                response.raise_for_status()
                page_rows, records = parse_cashflow_payload(response.content)
                if expected_records is None:
                    expected_records = records
                all_rows.extend(page_rows)
                if (
                    not page_rows
                    or len(all_rows) >= expected_records
                    or len(page_rows) < page_size
                ):
                    return all_rows
                page_no += 1
                break
            except requests.RequestException as exc:
                last_error = exc
                session_provider.refresh()
                sleep_seconds = backoff_seconds * (attempt + 1) + random.random()
                time.sleep(sleep_seconds)
                continue
        else:
            if last_error is not None:
                raise last_error
            raise RuntimeError(f"Failed to fetch cashflows for {target.wind_code}")
    return all_rows


def to_db_rows(target: TargetBond, cashflows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    fetched_at = datetime.now()
    rows: list[dict[str, Any]] = []
    for item in cashflows:
        rows.append(
            {
                "wind_code": target.wind_code,
                "sec_name": target.sec_name,
                "carry_date": target.carry_date,
                "maturity_date": target.maturity_date,
                "term_years": target.term_years,
                "interest_frequency": target.interest_frequency,
                "repayment_method": target.repayment_method,
                "clause": target.clause,
                "clause_item": target.clause_item,
                "prepayment_date": target.prepayment_date,
                "prepay_portion": target.prepay_portion,
                "prepay_method": target.prepay_method,
                "cashflow_date": normalize_date(item.get("date")),
                "payable_interest": normalize_decimal(item.get("payableInterest")),
                "payable_principal": normalize_decimal(item.get("payablePrincipal")),
                "cash_flow": normalize_decimal(item.get("cashFlow")),
                "cash_type": item.get("cashType") or "",
                "coupon_rate": normalize_decimal(item.get("couponRate")),
                "source": "WindBondDataWeb",
                "fetched_at": fetched_at,
            }
        )
    return rows


def upsert_rows(conn: pymysql.connections.Connection, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(UPSERT_SQL, rows)
    conn.commit()
    return len(rows)


def main() -> None:
    args = parse_args()
    args.report_path.parent.mkdir(parents=True, exist_ok=True)

    session_provider = SessionIdProvider(args.log_dir, args.session_id)

    conn = db_connect(args)
    try:
        create_table(conn)
        summary = load_summary(conn)
        targets = load_targets(conn, args.limit)
        if args.skip_loaded:
            targets = filter_unloaded_targets(conn, targets)

        report: dict[str, Any] = {
            "started_at": datetime.now().isoformat(),
            "session_id_suffix": session_provider.get()[-8:],
            "summary": summary,
            "mapped_targets": len(targets),
            "workers": args.workers,
            "page_size": args.page_size,
            "insert_batch_size": args.insert_batch_size,
            "max_retries": args.max_retries,
            "backoff_seconds": args.backoff_seconds,
            "skip_loaded": args.skip_loaded,
            "loaded_bonds": 0,
            "loaded_rows": 0,
            "empty_bonds": [],
            "errors": [],
        }

        pending_rows: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            future_map = {
                executor.submit(
                    fetch_cashflows_for_bond,
                    target,
                    session_provider,
                    args.page_size,
                    args.max_retries,
                    args.backoff_seconds,
                ): target
                for target in targets
            }
            for future in as_completed(future_map):
                target = future_map[future]
                try:
                    cashflows = future.result()
                    if not cashflows:
                        report["empty_bonds"].append(target.wind_code)
                        continue
                    report["loaded_bonds"] += 1
                    report["loaded_rows"] += len(cashflows)
                    pending_rows.extend(to_db_rows(target, cashflows))
                    if len(pending_rows) >= args.insert_batch_size:
                        upsert_rows(conn, pending_rows)
                        pending_rows.clear()
                    print(
                        f"loaded {target.wind_code} rows={len(cashflows)} "
                        f"progress={report['loaded_bonds']}/{len(targets)}"
                    )
                except Exception as exc:  # noqa: BLE001
                    report["errors"].append(
                        {
                            "wind_code": target.wind_code,
                            "sec_name": target.sec_name,
                            "error": repr(exc),
                        }
                    )
                    print(f"error {target.wind_code}: {exc}")

        if pending_rows:
            upsert_rows(conn, pending_rows)

        report["finished_at"] = datetime.now().isoformat()
        report["error_count"] = len(report["errors"])
        report["empty_count"] = len(report["empty_bonds"])
        args.report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
