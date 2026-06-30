from __future__ import annotations

import argparse
from pathlib import Path

from config import get_settings, require_env
from db import get_conn

DEFAULT_SCHEMA = "schema_postgres.sql"
DEFAULT_SEED = "seed_postgres.sql"


def apply_sql(path: str) -> None:
    sql = Path(path).read_text(encoding="utf-8")
    with get_conn(autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)


def main() -> None:
    settings = get_settings()
    require_env(settings.database_url, "DATABASE_URL")

    parser = argparse.ArgumentParser(description="Initialize the Postgres schema.")
    parser.add_argument("--schema", default=DEFAULT_SCHEMA, help="Schema SQL file")
    parser.add_argument("--seed", action="store_true", help="Seed sample data")
    args = parser.parse_args()

    apply_sql(args.schema)
    if args.seed:
        apply_sql(DEFAULT_SEED)

    print(f"Initialized database using {args.schema}")


if __name__ == "__main__":
    main()
