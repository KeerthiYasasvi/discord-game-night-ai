from __future__ import annotations

from datetime import date, timedelta


def week_start_for_date(value: date) -> date:
    weekday = value.weekday()  # Monday=0
    return value - timedelta(days=weekday)


def is_multiplayer_only(game_row: dict) -> bool:
    return bool(game_row.get("multiplayer_only"))
