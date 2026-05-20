from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import requests


FORMULA_ENDPOINT = "https://quantapi.10jqka.com.cn/quantapigw/api/datainterface_sdk/formula/v1/forward"
SUPER_COMMAND_REFERER = (
    "https://quantapi.10jqka.com.cn/gwstatic/static/ds_web/super-command-web/index.html#/DateSeries"
)
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
)
COOKIE_LINE_PATTERN = re.compile(r"^([^=]+)=(.*) \(domain: ([^,]+), path: ([^)]+)\)$")


@dataclass(frozen=True)
class CookieSpec:
    name: str
    value: str
    domain: str
    path: str


@dataclass(frozen=True)
class DataTypeSpec:
    item_id: str
    cnname: str | None
    enname: str | None
    data_type: str | None


@dataclass(frozen=True)
class SeriesPoint:
    formula_hash: str
    formula: str
    thscode: str
    obs_time: str
    item_id: str
    item_cnname: str | None
    item_enname: str | None
    data_type: str | None
    value_num: Decimal | None
    value_text: str | None
    raw_value: str | None
    source: str
    fetched_at: datetime


def parse_playwright_cookie_list(text: str) -> list[CookieSpec]:
    cookies: list[CookieSpec] = []
    for line in text.splitlines():
        match = COOKIE_LINE_PATTERN.match(line.strip())
        if not match:
            continue
        cookies.append(
            CookieSpec(
                name=match.group(1),
                value=match.group(2),
                domain=match.group(3),
                path=match.group(4),
            )
        )
    if not cookies:
        raise RuntimeError("No cookies were parsed from playwright-cli output")
    return cookies


def load_cookies_from_playwright_session(session_name: str) -> list[CookieSpec]:
    npx_executable = shutil.which("npx.cmd") or shutil.which("npx.exe") or shutil.which("npx")
    if not npx_executable:
        raise RuntimeError("npx was not found on PATH")
    result = subprocess.run(
        [
            npx_executable,
            "--yes",
            "--package",
            "@playwright/cli",
            "playwright-cli",
            "cookie-list",
            f"-s={session_name}",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return parse_playwright_cookie_list(result.stdout)


def build_requests_session(cookies: list[CookieSpec]) -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Referer": SUPER_COMMAND_REFERER,
            "User-Agent": DEFAULT_USER_AGENT,
        }
    )
    for cookie in cookies:
        session.cookies.set(cookie.name, cookie.value, domain=cookie.domain, path=cookie.path)
    return session


def fetch_formula_payload(session: requests.Session, formula: str, timeout_seconds: float = 30.0) -> dict[str, Any]:
    response = session.post(
        FORMULA_ENDPOINT,
        json={"formula": formula},
        timeout=timeout_seconds,
    )
    response.raise_for_status()
    outer = response.json()
    if int(outer.get("status_code", -1)) != 0:
        raise RuntimeError(f"THS formula request failed: {outer}")
    inner_data = outer.get("data")
    if not isinstance(inner_data, str):
        raise RuntimeError(f"Unexpected THS payload shape: {outer}")
    payload = json.loads(inner_data)
    if int(payload.get("errorcode", -1)) != 0:
        raise RuntimeError(f"THS inner payload failed: {payload}")
    return payload


def build_points_from_payload(
    *,
    formula: str,
    payload: dict[str, Any],
    fetched_at: datetime | None = None,
) -> list[SeriesPoint]:
    if fetched_at is None:
        fetched_at = datetime.now()
    formula_hash = hashlib.sha256(formula.encode("utf-8")).hexdigest()
    specs_by_item: dict[str, DataTypeSpec] = {}
    for item in payload.get("datatype", []):
        item_id = str(item.get("itemid", ""))
        specs_by_item[item_id] = DataTypeSpec(
            item_id=item_id,
            cnname=_none_if_blank(item.get("cnname")),
            enname=_none_if_blank(item.get("enname")),
            data_type=_none_if_blank(item.get("type")),
        )

    points: list[SeriesPoint] = []
    for table in payload.get("tables", []):
        thscode = str(table.get("thscode", "") or "")
        times = [str(value) for value in table.get("time", [])]
        values_by_item = table.get("table", {})
        if not isinstance(values_by_item, dict):
            raise ValueError(f"Unexpected table payload for formula {formula}: {table}")
        for item_id, values in values_by_item.items():
            if len(values) != len(times):
                raise ValueError(
                    f"Length mismatch for {item_id}: {len(values)} values vs {len(times)} timestamps"
                )
            spec = specs_by_item.get(str(item_id))
            for obs_time, raw_value in zip(times, values, strict=True):
                points.append(
                    SeriesPoint(
                        formula_hash=formula_hash,
                        formula=formula,
                        thscode=thscode,
                        obs_time=obs_time,
                        item_id=str(item_id),
                        item_cnname=spec.cnname if spec else None,
                        item_enname=spec.enname if spec else None,
                        data_type=spec.data_type if spec else None,
                        value_num=_to_decimal(raw_value),
                        value_text=_to_text_value(raw_value),
                        raw_value=_serialize_raw_value(raw_value),
                        source="THS_DS",
                        fetched_at=fetched_at,
                    )
                )
    return points


def point_to_row(point: SeriesPoint) -> dict[str, Any]:
    return {
        "formula_hash": point.formula_hash,
        "formula": point.formula,
        "thscode": point.thscode,
        "obs_time": point.obs_time,
        "item_id": point.item_id,
        "item_cnname": point.item_cnname,
        "item_enname": point.item_enname,
        "data_type": point.data_type,
        "value_num": point.value_num,
        "value_text": point.value_text,
        "raw_value": point.raw_value,
        "source": point.source,
        "fetched_at": point.fetched_at,
    }


def _none_if_blank(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _to_text_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return str(value)
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _serialize_raw_value(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
