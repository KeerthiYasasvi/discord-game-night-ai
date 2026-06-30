from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from psycopg.types.json import Jsonb

from config import get_settings, require_env
from db import execute, fetch_all, fetch_one
from logic.eligibility import week_start_for_date
from logic.llm_models import WeeklyIntelligencePayload
from services.openai_client import call_llm_json, hash_payload

PROMPT_VERSION = "weekly-intel-v1"


def _current_week_start():
    return week_start_for_date(datetime.now(timezone.utc).date())


def _get_or_create_week_id(week_start):
    row = fetch_one(
        """
        INSERT INTO weeks (week_start)
        VALUES (%s)
        ON CONFLICT (week_start) DO UPDATE SET week_start = EXCLUDED.week_start
        RETURNING week_id
        """,
        (week_start,),
    )
    return row["week_id"]


def _extract_metadata_tokens(metadata: dict) -> list[str]:
    tokens: set[str] = set()
    for key in ("genres", "tags"):
        for item in metadata.get(key, []) or []:
            name = item.get("name")
            if name:
                tokens.add(name.strip().lower())
    return sorted(tokens)


def _get_last_week_winner(week_start) -> dict | None:
    last_week_start = week_start - timedelta(days=7)
    row = fetch_one("SELECT week_id FROM weeks WHERE week_start = %s", (last_week_start,))
    if not row:
        return None
    last_week_id = row["week_id"]
    stored = fetch_one(
        """
        SELECT game_id
        FROM weekly_winner
        WHERE week_id = %s
        """,
        (last_week_id,),
    )
    if stored:
        game = fetch_one(
            "SELECT canonical_title, metadata_json FROM games WHERE game_id = %s",
            (stored["game_id"],),
        )
        if not game:
            return None
        metadata = game.get("metadata_json") or {}
        if isinstance(metadata, str):
            metadata = json.loads(metadata)
        tags = _extract_metadata_tokens(metadata)
        return {
            "game_id": stored["game_id"],
            "title": game["canonical_title"],
            "tags": tags,
            "upvotes": None,
            "downvotes": None,
        }
    winner = fetch_one(
        """
        SELECT
            s.game_id,
            COALESCE(SUM(CASE WHEN v.vote = 1 THEN 1 ELSE 0 END), 0) AS upvotes,
            COALESCE(SUM(CASE WHEN v.vote = -1 THEN 1 ELSE 0 END), 0) AS downvotes
        FROM suggestions s
        LEFT JOIN votes v ON v.suggestion_id = s.suggestion_id AND v.week_id = s.week_id
        WHERE s.week_id = %s
        GROUP BY s.game_id
        ORDER BY (COALESCE(SUM(CASE WHEN v.vote = 1 THEN 1 ELSE 0 END), 0) -
                  COALESCE(SUM(CASE WHEN v.vote = -1 THEN 1 ELSE 0 END), 0)) DESC,
                 COALESCE(SUM(CASE WHEN v.vote = 1 THEN 1 ELSE 0 END), 0) DESC
        LIMIT 1
        """,
        (last_week_id,),
    )
    if not winner:
        return None
    game = fetch_one(
        "SELECT canonical_title, metadata_json FROM games WHERE game_id = %s",
        (winner["game_id"],),
    )
    if not game:
        return None
    metadata = game.get("metadata_json") or {}
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    tags = _extract_metadata_tokens(metadata)
    return {
        "game_id": winner["game_id"],
        "title": game["canonical_title"],
        "tags": tags,
        "upvotes": winner["upvotes"],
        "downvotes": winner["downvotes"],
    }


def _build_payload(week_id: int, week_start) -> dict:
    suggestions = fetch_all(
        """
        SELECT
            s.suggestion_id,
            s.reason_text,
            g.canonical_title,
            COALESCE(SUM(CASE WHEN v.vote = 1 THEN 1 ELSE 0 END), 0) AS upvotes,
            COALESCE(SUM(CASE WHEN v.vote = -1 THEN 1 ELSE 0 END), 0) AS downvotes
        FROM suggestions s
        JOIN games g ON g.game_id = s.game_id
        LEFT JOIN votes v ON v.suggestion_id = s.suggestion_id AND v.week_id = s.week_id
        WHERE s.week_id = %s
        GROUP BY s.suggestion_id, s.reason_text, g.canonical_title
        ORDER BY s.suggestion_id
        """,
        (week_id,),
    )
    feedback = fetch_all(
        "SELECT text FROM feedback WHERE week_id = %s ORDER BY feedback_id",
        (week_id,),
    )
    recent_history = fetch_all(
        """
        SELECT w.week_start, wi.preference_profile_json, wi.variety_constraints_json
        FROM weekly_intelligence wi
        JOIN weeks w ON w.week_id = wi.week_id
        WHERE w.week_start < %s
        ORDER BY w.week_start DESC
        LIMIT 6
        """,
        (week_start,),
    )
    history_payload = []
    for row in recent_history:
        pref = row.get("preference_profile_json")
        if isinstance(pref, str):
            pref = json.loads(pref)
        variety = row.get("variety_constraints_json")
        if isinstance(variety, str):
            variety = json.loads(variety)
        history_payload.append(
            {
                "week_start": str(row["week_start"]),
                "preference_profile": pref,
                "variety_constraints": variety,
            }
        )

    last_week_winner = _get_last_week_winner(week_start)
    return {
        "week_start": str(week_start),
        "suggestions": suggestions,
        "feedback": [item["text"] for item in feedback],
        "recent_history": history_payload,
        "last_week_winner": last_week_winner,
    }


def main() -> None:
    settings = get_settings()
    require_env(settings.database_url, "DATABASE_URL")
    require_env(settings.openai_api_key, "OPENAI_API_KEY")

    week_start = _current_week_start()
    week_id = _get_or_create_week_id(week_start)

    payload = _build_payload(week_id, week_start)
    if not payload["suggestions"] and not payload["feedback"]:
        print("No suggestions or feedback for this week; skipping LLM call.")
        return

    input_hash = hash_payload(payload)
    existing = fetch_one(
        "SELECT input_hash FROM weekly_intelligence WHERE week_id = %s",
        (week_id,),
    )
    if existing and existing.get("input_hash") == input_hash:
        print("Weekly intelligence up-to-date; skipping LLM call.")
        return

    system_prompt = (
        "You summarize weekly multiplayer game preferences. "
        "Return JSON only matching the schema. "
        "Do not invent game titles or platform capabilities."
    )
    payload_json = json.dumps(payload, ensure_ascii=True)
    user_prompt = (
        "Use the suggestions, votes, feedback, recent history, and last week's winner to:\n"
        "1) Extract constraints per suggestion (players, mood, session length, avoid).\n"
        "2) Build a preference profile.\n"
        "3) Provide variety_constraints that rotate focus and avoid repeating explore tags used in the last "
        "two weeks unless strongly supported by votes/feedback.\n"
        "4) Write one weekly poll question with 2-4 options.\n"
        "5) Generate search queries (not game titles) for discovery.\n\n"
        f"Payload JSON:\n{payload_json}"
    )

    result, input_hash = call_llm_json(
        prompt_version=PROMPT_VERSION,
        input_payload=payload,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        schema_model=WeeklyIntelligencePayload,
    )
    parsed = WeeklyIntelligencePayload.model_validate(result)
    parsed_dump = parsed.model_dump()
    suggestion_ids = {item["suggestion_id"] for item in payload["suggestions"]}
    returned_ids = {item["suggestion_id"] for item in parsed_dump["constraints_per_suggestion"]}
    missing_ids = suggestion_ids - returned_ids
    if missing_ids:
        for suggestion_id in sorted(missing_ids):
            parsed_dump["constraints_per_suggestion"].append(
                {
                    "suggestion_id": suggestion_id,
                    "constraints": {"players": None, "mood": [], "session_length_minutes": None, "avoid": []},
                }
            )

    execute(
        """
        INSERT INTO weekly_intelligence (
            week_id,
            model_name,
            prompt_version,
            constraints_per_suggestion_json,
            preference_profile_json,
            variety_constraints_json,
            poll_json,
            discovery_queries_json,
            input_hash
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (week_id) DO UPDATE SET
            model_name = EXCLUDED.model_name,
            prompt_version = EXCLUDED.prompt_version,
            constraints_per_suggestion_json = EXCLUDED.constraints_per_suggestion_json,
            preference_profile_json = EXCLUDED.preference_profile_json,
            variety_constraints_json = EXCLUDED.variety_constraints_json,
            poll_json = EXCLUDED.poll_json,
            discovery_queries_json = EXCLUDED.discovery_queries_json,
            input_hash = EXCLUDED.input_hash,
            created_at = NOW()
        """,
        (
            week_id,
            settings.openai_model,
            PROMPT_VERSION,
            Jsonb(parsed_dump["constraints_per_suggestion"]),
            Jsonb(parsed_dump["preference_profile"]),
            Jsonb(parsed_dump["variety_constraints"]),
            Jsonb(parsed_dump["poll_json"]) if parsed_dump.get("poll_json") else None,
            Jsonb(parsed_dump["discovery_queries"]),
            input_hash,
        ),
    )

    print("Weekly intelligence stored.")


if __name__ == "__main__":
    main()
