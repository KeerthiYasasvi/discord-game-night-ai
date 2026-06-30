from __future__ import annotations

from typing import Any

import requests

from config import get_settings, require_env

BASE_URL = "https://api.rawg.io/api"


def _get(path: str, params: dict[str, Any] | None = None) -> dict:
    settings = get_settings()
    api_key = require_env(settings.rawg_api_key, "RAWG_API_KEY")
    query = params.copy() if params else {}
    query["key"] = api_key
    response = requests.get(f"{BASE_URL}{path}", params=query, timeout=15)
    response.raise_for_status()
    return response.json()


def search_games(query: str, page_size: int = 5) -> list[dict]:
    data = _get("/games", {"search": query, "page_size": page_size})
    return data.get("results", []) or []


def get_game_details(game_id: int) -> dict:
    return _get(f"/games/{game_id}")
