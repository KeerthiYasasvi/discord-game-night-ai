from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    database_url: str
    discord_token: str
    rawg_api_key: str
    openai_api_key: str
    guild_id: Optional[int]
    allowed_channel_id: Optional[int]
    announce_channel_id: Optional[int]
    openai_model: str


def _get_int_env(name: str) -> Optional[int]:
    value = os.getenv(name)
    if not value:
        return None
    value = value.strip()
    return int(value) if value else None


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL", "").strip(),
        discord_token=os.getenv("DISCORD_TOKEN", "").strip(),
        rawg_api_key=os.getenv("RAWG_API_KEY", "").strip(),
        openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
        guild_id=_get_int_env("GUILD_ID"),
        allowed_channel_id=_get_int_env("ALLOWED_CHANNEL_ID"),
        announce_channel_id=_get_int_env("ANNOUNCE_CHANNEL_ID"),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip(),
    )


def require_env(value: str, name: str) -> str:
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value
