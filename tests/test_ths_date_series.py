from __future__ import annotations

from decimal import Decimal

from china_bond_calculator.ths_date_series import build_points_from_payload, parse_playwright_cookie_list


def test_parse_playwright_cookie_list_extracts_cookie_metadata() -> None:
    output = """
### Result
ticket=abc123 (domain: .10jqka.com.cn, path: /)
Version=iFinD/SUPERCOMMAND/1.10.22.29_819608186 (domain: quantapi.10jqka.com.cn, path: /)
### Ran Playwright code
"""
    cookies = parse_playwright_cookie_list(output)
    assert len(cookies) == 2
    assert cookies[0].name == "ticket"
    assert cookies[0].domain == ".10jqka.com.cn"
    assert cookies[1].value == "iFinD/SUPERCOMMAND/1.10.22.29_819608186"


def test_build_points_from_payload_flattens_series_rows() -> None:
    payload = {
        "tables": [
            {
                "thscode": "230003.IB",
                "time": ["2026-04-08", "2026-04-09"],
                "table": {
                    "ths_ytm_bond": [2.31, 2.32],
                    "ths_note": ["A", None],
                },
            }
        ],
        "datatype": [
            {
                "itemid": "ths_ytm_bond",
                "cnname": "到期收益率",
                "enname": "Yield to Maturity",
                "type": "DT_DOUBLE",
            },
            {
                "itemid": "ths_note",
                "cnname": "备注",
                "enname": "Note",
                "type": "DT_STRING",
            },
        ],
    }

    points = build_points_from_payload(formula="THS_DS(...)", payload=payload)

    assert len(points) == 4
    first = points[0]
    assert first.thscode == "230003.IB"
    assert first.obs_time == "2026-04-08"
    assert first.item_id == "ths_ytm_bond"
    assert first.item_cnname == "到期收益率"
    assert first.value_num == Decimal("2.31")
    assert first.value_text == "2.31"

    last = points[-1]
    assert last.item_id == "ths_note"
    assert last.obs_time == "2026-04-09"
    assert last.value_num is None
    assert last.value_text is None
