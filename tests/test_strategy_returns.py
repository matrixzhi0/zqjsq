from __future__ import annotations

from datetime import date

from china_bond_calculator.research.strategy_returns import (
    FairValueCandidate,
    add_months,
    parse_tenor_label,
    resolve_nearest_exit_date,
    select_candidates,
)


def test_parse_tenor_label_supports_month_and_year_tokens() -> None:
    assert parse_tenor_label("3M") == 0.25
    assert parse_tenor_label("2Y") == 2.0
    assert parse_tenor_label("0D") == 0.0


def test_add_months_handles_month_end() -> None:
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2025, 1, 31), 1) == date(2025, 2, 28)


def test_select_candidates_picks_nearest_target_tenor() -> None:
    candidates = [
        FairValueCandidate(date(2025, 6, 30), "A", "treasury", "A", "issuer", 0.32, 1.1, 1.0, "basic"),
        FairValueCandidate(date(2025, 6, 30), "B", "treasury", "B", "issuer", 0.95, 1.2, 1.0, "basic"),
        FairValueCandidate(date(2025, 6, 30), "C", "treasury", "C", "issuer", 5.3, 1.3, 1.0, "basic"),
    ]

    selections = select_candidates(candidates=candidates, roll_tenors=["3M"], long_tenors=["5Y"])

    assert len(selections) == 2
    assert {item.code for item in selections} == {"A", "C"}


def test_resolve_nearest_exit_date_chooses_closest_available_date() -> None:
    dates = [date(2025, 7, 29), date(2025, 7, 31), date(2025, 8, 4)]

    resolved = resolve_nearest_exit_date(dates, date(2025, 6, 30), date(2025, 7, 30))

    assert resolved == date(2025, 7, 29)
