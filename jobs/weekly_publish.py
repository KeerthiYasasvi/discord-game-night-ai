from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import discord

from config import get_settings, require_env
from db import execute, fetch_all, fetch_one
from logic.eligibility import week_start_for_date
from logic.llm_models import Constraints
from logic.ranking import rank_games
from services.rawg_client import search_games


def _current_week_start():
    return week_start_for_date(datetime.now(timezone.utc).date())


def _get_week_id(week_start):
    row = fetch_one("SELECT week_id FROM weeks WHERE week_start = %s", (week_start,))
    return row["week_id"] if row else None


def _format_poll(poll_json: dict) -> tuple[str, list[str]]:
    question = poll_json.get("question", "Weekly poll")
    options = poll_json.get("options", [])
    lines = [question, ""]
    for idx, option in enumerate(options, start=1):
        lines.append(f"{idx}. {option}")
    return "\n".join(lines), options


def _load_json(value):
    if not value:
        return None
    if isinstance(value, str):
        return json.loads(value)
    return value


def _extract_metadata_tokens(metadata: dict) -> set[str]:
    tokens: set[str] = set()
    for key in ("genres", "tags"):
        for item in metadata.get(key, []) or []:
            name = item.get("name")
            if name:
                tokens.add(name.strip().lower())
    return tokens


def _get_last_week_winner_tags(week_start) -> set[str]:
    last_week_start = week_start - timedelta(days=7)
    row = fetch_one("SELECT week_id FROM weeks WHERE week_start = %s", (last_week_start,))
    if not row:
        return set()
    last_week_id = row["week_id"]
    stored = fetch_one(
        "SELECT game_id FROM weekly_winner WHERE week_id = %s",
        (last_week_id,),
    )
    if not stored:
        return set()
    game = fetch_one(
        "SELECT metadata_json FROM games WHERE game_id = %s",
        (stored["game_id"],),
    )
    if not game:
        return set()
    metadata = game.get("metadata_json") or {}
    metadata = _load_json(metadata) or {}
    return _extract_metadata_tokens(metadata)


def _seed_tags(preference_profile: dict | None, variety_constraints: dict | None) -> list[str]:
    if variety_constraints:
        explore = variety_constraints.get("explore") or []
        if explore:
            return [str(tag).strip().lower() for tag in explore if tag][:3]
    if preference_profile:
        moods = preference_profile.get("preferred_moods") or []
        if moods:
            return [str(tag).strip().lower() for tag in moods if tag][:3]
        genres = preference_profile.get("preferred_genres") or []
        if genres:
            return [str(tag).strip().lower() for tag in genres if tag][:3]
    return []


def _build_candidates(
    week_id: int,
    week_start,
    preference_profile: dict | None,
    variety_constraints: dict | None,
) -> list[dict]:
    games = fetch_all(
        """
        SELECT *
        FROM games
        WHERE multiplayer_only = TRUE
        """
    )
    seed_tags = _seed_tags(preference_profile, variety_constraints)
    constraints = Constraints(
        players=None,
        mood=seed_tags,
        session_length_minutes=None,
        avoid=[],
    )
    winner_tags = _get_last_week_winner_tags(week_start)
    return rank_games(
        games,
        constraints,
        preference_profile=preference_profile,
        variety_constraints=variety_constraints,
        winner_tags=winner_tags if winner_tags else None,
        winner_decay=0.6,
        limit=5,
    )


async def _finalize_winner(channel: discord.abc.Messageable, week_id: int) -> bool:
    existing = fetch_all(
        """
        SELECT game_id, rank, recommendation_message_id
        FROM weekly_recommendations
        WHERE week_id = %s
        ORDER BY rank
        """,
        (week_id,),
    )
    if not existing:
        return False
    message_id = existing[0].get("recommendation_message_id")
    if not message_id:
        return False

    message = await channel.fetch_message(message_id)
    emoji_map = {1: "1️⃣", 2: "2️⃣", 3: "3️⃣", 4: "4️⃣", 5: "5️⃣"}
    counts: dict[int, int] = {row["rank"]: 0 for row in existing}
    for reaction in message.reactions:
        emoji = str(reaction.emoji)
        for rank, expected in emoji_map.items():
            if emoji == expected and rank in counts:
                counts[rank] = max(reaction.count - 1, 0)

    winning_rank = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]
    winner_row = next(row for row in existing if row["rank"] == winning_rank)
    winner_game = fetch_one(
        "SELECT canonical_title FROM games WHERE game_id = %s",
        (winner_row["game_id"],),
    )
    execute(
        """
        INSERT INTO weekly_winner (week_id, game_id, recommendation_message_id)
        VALUES (%s, %s, %s)
        ON CONFLICT (week_id) DO UPDATE SET
            game_id = EXCLUDED.game_id,
            recommendation_message_id = EXCLUDED.recommendation_message_id,
            decided_at = NOW()
        """,
        (week_id, winner_row["game_id"], message_id),
    )
    await channel.send(f"Weekly winner: {winner_game['canonical_title']} (rank {winning_rank}).")
    return True


def _should_auto_finalize(week_id: int, cutoff_hours: int) -> bool:
    if cutoff_hours <= 0:
        return False
    winner = fetch_one("SELECT game_id FROM weekly_winner WHERE week_id = %s", (week_id,))
    if winner:
        return False
    row = fetch_one(
        """
        SELECT MIN(created_at) AS created_at
        FROM weekly_recommendations
        WHERE week_id = %s
        """,
        (week_id,),
    )
    if not row or not row.get("created_at"):
        return False
    created_at = row["created_at"]
    now = datetime.now(timezone.utc)
    return created_at <= now - timedelta(hours=cutoff_hours)


async def _post_weekly(finalize: bool, auto_finalize_hours: int | None) -> None:
    settings = get_settings()
    require_env(settings.discord_token, "DISCORD_TOKEN")
    require_env(settings.database_url, "DATABASE_URL")

    channel_id = settings.announce_channel_id or settings.allowed_channel_id
    if not channel_id:
        raise RuntimeError("ANNOUNCE_CHANNEL_ID or ALLOWED_CHANNEL_ID must be set.")

    week_start = _current_week_start()
    week_id = _get_week_id(week_start)
    if not week_id:
        print("No week found for current date.")
        return

    intel = fetch_one(
        """
        SELECT poll_json, discovery_queries_json, preference_profile_json, variety_constraints_json
        FROM weekly_intelligence
        WHERE week_id = %s
        """,
        (week_id,),
    )
    if not intel:
        print("No weekly intelligence found.")
        return

    intents = discord.Intents.none()
    client = discord.Client(intents=intents)

    @client.event
    async def on_ready() -> None:
        channel = await client.fetch_channel(channel_id)

        if finalize:
            success = await _finalize_winner(channel, week_id)
            if not success:
                await channel.send("No weekly recommendations found to finalize.")
            await client.close()
            return

        poll_json = intel.get("poll_json")
        if poll_json:
            poll_text, options = _format_poll(poll_json)
            poll_message = await channel.send(poll_text)
            number_reactions = ["1️⃣", "2️⃣", "3️⃣", "4️⃣"]
            for idx, _ in enumerate(options):
                if idx < len(number_reactions):
                    await poll_message.add_reaction(number_reactions[idx])

        discovery_queries = intel.get("discovery_queries_json") or []
        if discovery_queries:
            lines = ["Discovery picks:"]
            for query in discovery_queries:
                results = await asyncio.to_thread(search_games, query, 3)
                titles = [item.get("name") for item in results if item.get("name")]
                if titles:
                    lines.append(f"- {query}: {', '.join(titles)}")
            await channel.send("\n".join(lines))

        existing = fetch_one(
            "SELECT recommendation_message_id FROM weekly_recommendations WHERE week_id = %s",
            (week_id,),
        )
        if existing:
            if auto_finalize_hours and _should_auto_finalize(week_id, auto_finalize_hours):
                await _finalize_winner(channel, week_id)
            await client.close()
            return

        preference_profile = _load_json(intel.get("preference_profile_json"))
        variety_constraints = _load_json(intel.get("variety_constraints_json"))
        candidates = _build_candidates(week_id, week_start, preference_profile, variety_constraints)
        if candidates:
            lines = ["Top 5 candidates (vote with reactions):"]
            for idx, game in enumerate(candidates, start=1):
                lines.append(f"{idx}. {game['canonical_title']}")
            rec_message = await channel.send("\n".join(lines))
            number_reactions = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣"]
            for idx, _ in enumerate(candidates):
                if idx < len(number_reactions):
                    await rec_message.add_reaction(number_reactions[idx])

            execute("DELETE FROM weekly_recommendations WHERE week_id = %s", (week_id,))
            for idx, game in enumerate(candidates, start=1):
                execute(
                    """
                    INSERT INTO weekly_recommendations (week_id, game_id, rank, recommendation_message_id)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (week_id, game["game_id"], idx, rec_message.id),
                )

        if auto_finalize_hours and _should_auto_finalize(week_id, auto_finalize_hours):
            await _finalize_winner(channel, week_id)

        await client.close()

    await client.start(settings.discord_token)


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish weekly poll, discovery picks, and candidates.")
    parser.add_argument("--finalize", action="store_true", help="Finalize winner from reactions")
    parser.add_argument(
        "--auto-finalize-hours",
        type=int,
        default=None,
        help="Finalize automatically if recommendations are older than this many hours",
    )
    args = parser.parse_args()
    asyncio.run(_post_weekly(args.finalize, args.auto_finalize_hours))


if __name__ == "__main__":
    main()
