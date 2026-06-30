from __future__ import annotations

from db import fetch_all
from config import get_settings, require_env

settings = get_settings()
require_env(settings.database_url, "DATABASE_URL")

tables = fetch_all(
    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
)
print([table["tablename"] for table in tables])
