from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import re
import traceback
from typing import Optional

import discord
from discord import app_commands
from psycopg.types.json import Jsonb

from config import get_settings, require_env
from db import execute, fetch_all, fetch_one
from logic.baselines import MOOD_TAGS
from logic.eligibility import is_multiplayer_only, week_start_for_date
from logic.llm_models import Constraints, DisambiguationQuestion, PickParseResult, PlayerRange
from logic.ranking import rank_games
from services.openai_client import call_llm_json
from services.rawg_client import get_game_details, search_games


SETTINGS = get_settings()
THUMBS_UP = "\N{THUMBS UP SIGN}"
THUMBS_DOWN = "\N{THUMBS DOWN SIGN}"
MULTIPLAYER_TAGS = {
    "multiplayer",
    "co-op",
    "cooperative",
    "online co-op",
    "local co-op",
    "online multiplayer",
    "local multiplayer",
    "mmo",
    "massively multiplayer",
}
SINGLEPLAYER_TAGS = {
    "singleplayer",
    "single player",
    "single-player",
}


def _current_week_start() -> date:
    return week_start_for_date(datetime.now(timezone.utc).date())


def _get_or_create_week_id(week_start: date) -> int:
    row = fetch_one(
        """
        INSERT INTO weeks (week_start)
        VALUES (%s)
        ON CONFLICT (week_start) DO UPDATE SET week_start = EXCLUDED.week_start
        RETURNING week_id
        """,
        (week_start,),
    )
    if not row:
        raise RuntimeError("Failed to create week row")
    return row["week_id"]


def _parse_provider_id(title: str) -> Optional[int]:
    cleaned = title.strip().lower()
    if cleaned.startswith("rawg:"):
        cleaned = cleaned.replace("rawg:", "", 1).strip()
    if cleaned.isdigit():
        return int(cleaned)
    return None


def _normalize_title(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.strip().lower())


def _abbrev_title(value: str) -> str:
    tokens = re.split(r"[^a-z0-9]+", value.strip().lower())
    parts: list[str] = []
    for token in tokens:
        if not token:
            continue
        parts.append(token if token.isdigit() else token[0])
    return "".join(parts)


def _normalize_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.strip().lower())


def _extract_metadata_tokens(metadata: dict) -> set[str]:
    tokens: set[str] = set()
    for key in ("genres", "tags"):
        for item in metadata.get(key, []) or []:
            name = item.get("name")
            if name:
                tokens.add(name.strip().lower())
    return tokens


def _parse_tags(value: Optional[str]) -> list[str]:
    if not value:
        return []
    parts = re.split(r"[,;/]+", value)
    tags = [part.strip().lower() for part in parts if part.strip()]
    return tags


def _game_matches_tags(game: dict, tags: list[str]) -> bool:
    if not tags:
        return False
    metadata = game.get("metadata_json") or {}
    tokens = _extract_metadata_tokens(metadata)
    normalized_tokens = {_normalize_token(token) for token in tokens if token}

    for tag in tags:
        if not tag:
            continue
        if tag in MOOD_TAGS:
            if tokens.intersection(MOOD_TAGS[tag]):
                return True
            if {_normalize_token(t) for t in MOOD_TAGS[tag]}.intersection(normalized_tokens):
                return True
            continue
        if tag in tokens or _normalize_token(tag) in normalized_tokens:
            return True
    return False


def _get_last_week_winner_tags(week_start: date) -> set[str]:
    last_week_start = week_start - timedelta(days=7)
    row = fetch_one("SELECT week_id FROM weeks WHERE week_start = %s", (last_week_start,))
    if not row:
        return set()
    last_week_id = row["week_id"]
    stored = fetch_one(
        "SELECT game_id FROM weekly_winner WHERE week_id = %s",
        (last_week_id,),
    )
    if stored:
        game = fetch_one(
            "SELECT metadata_json FROM games WHERE game_id = %s",
            (stored["game_id"],),
        )
        if not game:
            return set()
        metadata = game.get("metadata_json") or {}
        if isinstance(metadata, str):
            metadata = json.loads(metadata)
        return _extract_metadata_tokens(metadata)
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
        return set()
    game = fetch_one(
        "SELECT metadata_json FROM games WHERE game_id = %s",
        (winner["game_id"],),
    )
    if not game:
        return set()
    metadata = game.get("metadata_json") or {}
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    return _extract_metadata_tokens(metadata)


def _get_repeat_explore_tags(week_start: date) -> list[str]:
    rows = fetch_all(
        """
        SELECT wi.variety_constraints_json
        FROM weekly_intelligence wi
        JOIN weeks w ON w.week_id = wi.week_id
        WHERE w.week_start < %s
        ORDER BY w.week_start DESC
        LIMIT 2
        """,
        (week_start,),
    )
    if len(rows) < 2:
        return []
    explore_sets: list[set[str]] = []
    for row in rows:
        variety = row.get("variety_constraints_json") or {}
        if isinstance(variety, str):
            variety = json.loads(variety)
        explore = variety.get("explore", []) or []
        explore_sets.append({str(tag).strip().lower() for tag in explore if tag})
    if len(explore_sets) < 2:
        return []
    repeated = explore_sets[0].intersection(explore_sets[1])
    return sorted(repeated)


def _find_games_by_title_or_id(title: str) -> list[dict]:
    provider_id = _parse_provider_id(title)
    if provider_id is not None:
        row = fetch_one(
            """
            SELECT *
            FROM games
            WHERE provider = 'rawg' AND provider_game_id = %s
            """,
            (provider_id,),
        )
        return [row] if row else []

    cleaned = title.strip()
    normalized = _normalize_title(cleaned)
    candidates: dict[int, dict] = {}
    ordered_ids: list[int] = []

    def add_rows(rows: list[dict]) -> None:
        for row in rows:
            game_id = row["game_id"]
            if game_id not in candidates:
                candidates[game_id] = row
                ordered_ids.append(game_id)

    exact = fetch_all(
        """
        SELECT *
        FROM games
        WHERE canonical_title ILIKE %s
        """,
        (cleaned,),
    )
    add_rows(exact)

    if normalized:
        normalized_rows = fetch_all(
            """
            SELECT *
            FROM games
            WHERE regexp_replace(lower(canonical_title), '[^a-z0-9]+', '', 'g') = %s
            """,
            (normalized,),
        )
        add_rows(normalized_rows)

    slug_rows = fetch_all(
        """
        SELECT *
        FROM games
        WHERE metadata_json ? 'slug'
          AND lower(metadata_json->>'slug') = %s
        """,
        (cleaned.lower(),),
    )
    add_rows(slug_rows)

    alt_rows = fetch_all(
        """
        SELECT *
        FROM games
        WHERE metadata_json ? 'alternative_names'
          AND EXISTS (
            SELECT 1
            FROM jsonb_array_elements_text(metadata_json->'alternative_names') alt
            WHERE lower(alt) = %s
          )
        """,
        (cleaned.lower(),),
    )
    add_rows(alt_rows)

    if len(cleaned) >= 4:
        partial_rows = fetch_all(
            """
            SELECT *
            FROM games
            WHERE canonical_title ILIKE %s
            ORDER BY char_length(canonical_title)
            LIMIT 5
            """,
            (f"%{cleaned}%",),
        )
        add_rows(partial_rows)

    if ordered_ids:
        return [candidates[game_id] for game_id in ordered_ids]

    if normalized and len(normalized) <= 6:
        all_games = fetch_all("SELECT * FROM games")
        abbrev = _abbrev_title(cleaned)
        matches = [game for game in all_games if _abbrev_title(game["canonical_title"]) == abbrev]
        return matches

    return []


def _ensure_allowed_channel(interaction: discord.Interaction) -> bool:
    if SETTINGS.allowed_channel_id and interaction.channel_id != SETTINGS.allowed_channel_id:
        raise app_commands.CheckFailure("Command is restricted to the configured channel.")
    return True


def _log_exception(context: str, error: BaseException) -> None:
    print(f"{context}: {error.__class__.__name__}: {error}")
    traceback.print_exception(type(error), error, error.__traceback__)


def _collect_rawg_tags(metadata: dict) -> set[str]:
    tags: set[str] = set()
    for key in ("tags", "genres"):
        for item in metadata.get(key, []) or []:
            name = item.get("name")
            if name:
                tags.add(name.strip().lower())
    return tags


def _infer_multiplayer_flag(metadata: dict) -> tuple[Optional[bool], list[str]]:
    tags = _collect_rawg_tags(metadata)
    multiplayer_hits = sorted(tag for tag in tags if tag in MULTIPLAYER_TAGS)
    singleplayer_hits = sorted(tag for tag in tags if tag in SINGLEPLAYER_TAGS)

    if multiplayer_hits:
        return True, multiplayer_hits
    if singleplayer_hits:
        return False, singleplayer_hits
    return None, []


class DisambiguationView(discord.ui.View):
    def __init__(self, user_id: int):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.choice: Optional[str] = None
        self._event = asyncio.Event()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.user_id

    @discord.ui.button(label="A", style=discord.ButtonStyle.primary)
    async def choose_a(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.choice = "A"
        self._event.set()
        await interaction.response.defer()
        self.stop()

    @discord.ui.button(label="B", style=discord.ButtonStyle.primary)
    async def choose_b(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        self.choice = "B"
        self._event.set()
        await interaction.response.defer()
        self.stop()

    async def wait_for_choice(self) -> Optional[str]:
        try:
            await asyncio.wait_for(self._event.wait(), timeout=self.timeout)
        except asyncio.TimeoutError:
            return None
        return self.choice


intents = discord.Intents.default()
intents.reactions = True

client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)


@client.event
async def on_ready() -> None:
    if SETTINGS.guild_id:
        guild = discord.Object(id=SETTINGS.guild_id)
        tree.copy_global_to(guild=guild)
        await tree.sync(guild=guild)
    else:
        await tree.sync()
    print(f"Logged in as {client.user}")


async def enforce_channel(interaction: discord.Interaction) -> bool:
    return _ensure_allowed_channel(interaction)


channel_check = app_commands.check(enforce_channel)


@tree.command(name="suggest", description="Suggest a multiplayer-only game for this week.")
@app_commands.describe(title="Game title or RAWG id (rawg:1234)", reason="Why this game?")
@channel_check
async def suggest(interaction: discord.Interaction, title: str, reason: str) -> None:
    await interaction.response.defer(ephemeral=True)

    if not interaction.channel:
        await interaction.followup.send("This command must be used in a server channel.")
        return

    matches = _find_games_by_title_or_id(title)
    if not matches:
        await interaction.followup.send(
            "That game is not in the local catalog. Ask an admin to add it."
        )
        return
    if len(matches) > 1:
        preview = []
        for row in matches[:5]:
            rawg_id = row.get("provider_game_id")
            suffix = f" (rawg:{rawg_id})" if rawg_id else ""
            preview.append(f"- {row['canonical_title']}{suffix}")
        await interaction.followup.send(
            "Multiple matches found. Use the exact title or a RAWG id:\n" + "\n".join(preview)
        )
        return
    game = matches[0]
    if not is_multiplayer_only(game):
        await interaction.followup.send("That game is not marked multiplayer-only, so it can't be suggested.")
        return

    week_id = _get_or_create_week_id(_current_week_start())
    existing = fetch_one(
        "SELECT suggestion_id FROM suggestions WHERE week_id = %s AND game_id = %s",
        (week_id, game["game_id"]),
    )
    if existing:
        await interaction.followup.send("That game is already suggested for this week.")
        return

    suggestion = fetch_one(
        """
        INSERT INTO suggestions (week_id, user_id, raw_title, game_id, reason_text)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING suggestion_id
        """,
        (week_id, interaction.user.id, title.strip(), game["game_id"], reason.strip()),
    )
    suggestion_id = suggestion["suggestion_id"]

    embed = discord.Embed(
        title=game["canonical_title"],
        description=reason.strip(),
        color=discord.Color.blue(),
    )
    metadata = game.get("metadata_json") or {}
    genres = ", ".join([g.get("name") for g in metadata.get("genres", []) if g.get("name")])
    if genres:
        embed.add_field(name="Genres", value=genres, inline=False)
    embed.set_footer(text=f"Suggestion #{suggestion_id}")

    message = await interaction.channel.send(embed=embed)
    await message.add_reaction(THUMBS_UP)
    await message.add_reaction(THUMBS_DOWN)

    execute(
        "UPDATE suggestions SET suggestion_message_id = %s WHERE suggestion_id = %s",
        (message.id, suggestion_id),
    )

    await interaction.followup.send("Suggestion posted for voting.")


@tree.command(name="pick", description="Pick a multiplayer-only game using required tags.")
@app_commands.describe(
    players="Player count",
    tags="Tags/keywords (e.g., co-op, tactical, horror)",
)
@channel_check
async def pick(
    interaction: discord.Interaction,
    tags: str,
    players: Optional[int] = None,
) -> None:
    await interaction.response.defer(ephemeral=True)

    players_range = None
    if players:
        players_range = PlayerRange(min_players=players, max_players=players)
    constraints = Constraints(
        players=players_range,
        mood=_parse_tags(tags),
        session_length_minutes=None,
        avoid=[],
    )

    if not constraints.mood:
        await interaction.followup.send("Please provide at least one tag/keyword for picking.")
        return

    week_start = _current_week_start()
    week_id = _get_or_create_week_id(week_start)
    preference_profile = None
    variety_constraints = None
    row = fetch_one(
        """
        SELECT preference_profile_json, variety_constraints_json
        FROM weekly_intelligence
        WHERE week_id = %s
        """,
        (week_id,),
    )
    if not row:
        row = fetch_one(
            """
            SELECT wi.preference_profile_json, wi.variety_constraints_json
            FROM weekly_intelligence wi
            JOIN weeks w ON w.week_id = wi.week_id
            ORDER BY w.week_start DESC
            LIMIT 1
            """
        )
    if row:
        preference_profile = row.get("preference_profile_json")
        if isinstance(preference_profile, str):
            preference_profile = json.loads(preference_profile)
        variety_constraints = row.get("variety_constraints_json")
        if isinstance(variety_constraints, str):
            variety_constraints = json.loads(variety_constraints)

    games = fetch_all(
        """
        SELECT *
        FROM games
        WHERE multiplayer_only = TRUE
        """
    )
    filtered_games = [game for game in games if _game_matches_tags(game, constraints.mood)]
    if not filtered_games:
        await interaction.followup.send(
            "No games match those tags in the local catalog yet."
        )
        return

    repeat_tags = _get_repeat_explore_tags(week_start)
    if repeat_tags:
        filtered_games = [
            game for game in filtered_games if not _game_matches_tags(game, repeat_tags)
        ]
        if not filtered_games:
            await interaction.followup.send(
                "All matches used explore tags from the last two weeks. Try a different tag."
            )
            return

    winner_tags = _get_last_week_winner_tags(week_start)
    picks = rank_games(
        filtered_games,
        constraints,
        preference_profile=preference_profile,
        variety_constraints=variety_constraints,
        winner_tags=winner_tags if winner_tags else None,
        winner_decay=0.6,
        limit=5,
    )
    if not picks:
        picks = filtered_games[:1]
    if not picks:
        await interaction.followup.send("No eligible games found in the catalog yet.")
        return

    lines = []
    for game in picks:
        lines.append(f"- {game['canonical_title']}")
    await interaction.followup.send("Recommended picks:\n" + "\n".join(lines))


@tree.command(name="pick_text", description="Pick a multiplayer-only game using free text.")
@app_commands.describe(text="Free text describing the game session")
@channel_check
async def pick_text(
    interaction: discord.Interaction,
    text: str,
) -> None:
    await interaction.response.defer(ephemeral=True)

    system_prompt = (
        "You extract structured multiplayer session constraints from free text. "
        "Return JSON only. Do not infer specific game titles."
    )
    user_prompt = f"Text: {text}"
    result, _ = await asyncio.to_thread(
        call_llm_json,
        prompt_version="pick-parse-v1",
        input_payload={"text": text},
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        schema_model=PickParseResult,
    )
    parsed = PickParseResult.model_validate(result)
    constraints = parsed.constraints
    constraints.session_length_minutes = None

    if not constraints.mood:
        await interaction.followup.send(
            "Please include at least one tag/keyword in your text (e.g., co-op, horror, tactical)."
        )
        return


@tree.command(name="feedback", description="Provide feedback for weekly intelligence.")
@app_commands.describe(text="Feedback", game="Optional game title (must exist in catalog)")
@channel_check
async def feedback(interaction: discord.Interaction, text: str, game: Optional[str] = None) -> None:
    await interaction.response.defer(ephemeral=True)
    game_row = None
    if game:
        matches = _find_games_by_title_or_id(game)
        if not matches:
            await interaction.followup.send(
                "That game is not in the local catalog. Ask an admin to add it."
            )
            return
        if len(matches) > 1:
            preview = []
            for row in matches[:5]:
                rawg_id = row.get("provider_game_id")
                suffix = f" (rawg:{rawg_id})" if rawg_id else ""
                preview.append(f"- {row['canonical_title']}{suffix}")
            await interaction.followup.send(
                "Multiple matches found. Use the exact title or a RAWG id:\n" + "\n".join(preview)
            )
            return
        game_row = matches[0]
    week_id = _get_or_create_week_id(_current_week_start())
    feedback_text = text.strip()
    if game_row:
        feedback_text = f"[game:{game_row['game_id']}:{game_row['canonical_title']}] {feedback_text}"
    execute(
        """
        INSERT INTO feedback (week_id, user_id, text)
        VALUES (%s, %s, %s)
        """,
        (week_id, interaction.user.id, feedback_text),
    )
    if game_row:
        await interaction.followup.send(
            f"Feedback saved for {game_row['canonical_title']} (this week). Thanks!"
        )
    else:
        await interaction.followup.send("Feedback saved for this week. Thanks!")


@tree.command(name="admin_add_game", description="Admin: add a game to the local catalog.")
@app_commands.describe(title="Game title", multiplayer_only="Is this game multiplayer-only?")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.guild_only()
@channel_check
async def admin_add_game(interaction: discord.Interaction, title: str, multiplayer_only: bool) -> None:
    await interaction.response.defer(thinking=True, ephemeral=True)
    try:
        results = await asyncio.to_thread(search_games, title.strip(), 5)
    except Exception as exc:
        _log_exception("RAWG search failed", exc)
        await interaction.followup.send("RAWG search failed. Check logs for details.")
        return
    if not results:
        await interaction.followup.send("RAWG returned no matches.")
        return

    chosen = results[0]
    if len(results) > 1:
        option_a = results[0]
        option_b = results[1]
        system_prompt = (
            "You are a concise assistant that asks a single A/B disambiguation question. "
            "Return JSON only."
        )
        user_prompt = (
            "Write one short question to pick between two game titles.\n"
            f"A: {option_a.get('name')} ({option_a.get('released')})\n"
            f"B: {option_b.get('name')} ({option_b.get('released')})"
        )
        try:
            question_payload, _ = await asyncio.to_thread(
                call_llm_json,
                prompt_version="rawg-disambig-v1",
                input_payload={"a": option_a.get("name"), "b": option_b.get("name")},
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                schema_model=DisambiguationQuestion,
            )
            question = DisambiguationQuestion.model_validate(question_payload).question
        except Exception as exc:
            _log_exception("Disambiguation LLM failed", exc)
            question = "Which game did you mean?"
        view = DisambiguationView(interaction.user.id)
        content = f"{question}\nA) {option_a.get('name')}\nB) {option_b.get('name')}"
        await interaction.followup.send(content=content, view=view, ephemeral=True)
        choice = await view.wait_for_choice()
        if not choice:
            await interaction.followup.send("Timed out waiting for a choice.")
            return
        chosen = option_a if choice == "A" else option_b

    game_id = int(chosen["id"])
    existing = fetch_one(
        """
        SELECT game_id, canonical_title
        FROM games
        WHERE provider = 'rawg' AND provider_game_id = %s
        """,
        (game_id,),
    )
    if existing:
        await interaction.followup.send(
            f"Game already exists in database: {existing['canonical_title']} (game_id={existing['game_id']})."
        )
        return

    title_candidate = chosen.get("name") or title.strip()
    existing_title = fetch_one(
        """
        SELECT game_id, canonical_title
        FROM games
        WHERE canonical_title ILIKE %s
        """,
        (title_candidate,),
    )
    if existing_title:
        await interaction.followup.send(
            f"Game already exists in database: {existing_title['canonical_title']} (game_id={existing_title['game_id']})."
        )
        return
    try:
        details = await asyncio.to_thread(get_game_details, game_id)
    except Exception as exc:
        _log_exception("RAWG details failed", exc)
        await interaction.followup.send("RAWG details lookup failed. Check logs for details.")
        return

    rawg_multiplayer, rawg_signals = _infer_multiplayer_flag(details)
    if rawg_multiplayer is None:
        effective_multiplayer = multiplayer_only
        multiplayer_note = "RAWG tags did not clarify; used your selection."
    else:
        effective_multiplayer = rawg_multiplayer
        detected = "multiplayer" if rawg_multiplayer else "singleplayer"
        multiplayer_note = f"RAWG tags suggest {detected} ({', '.join(rawg_signals)})."
        if rawg_multiplayer != multiplayer_only:
            multiplayer_note += " Stored value overridden."

    row = fetch_one(
        """
        INSERT INTO games (provider, provider_game_id, canonical_title, multiplayer_only, metadata_json, metadata_fetched_at)
        VALUES ('rawg', %s, %s, %s, %s, NOW())
        ON CONFLICT (provider, provider_game_id) DO UPDATE SET
            canonical_title = EXCLUDED.canonical_title,
            multiplayer_only = EXCLUDED.multiplayer_only,
            metadata_json = EXCLUDED.metadata_json,
            metadata_fetched_at = NOW(),
            updated_at = NOW()
        RETURNING game_id
        """,
        (game_id, details.get("name") or title.strip(), effective_multiplayer, Jsonb(details)),
    )

    await interaction.followup.send(
        f"Saved {details.get('name')} (game_id={row['game_id']}, RAWG {game_id}). {multiplayer_note}"
    )


@client.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent) -> None:
    if not client.user or payload.user_id == client.user.id:
        return
    emoji = str(payload.emoji)
    if emoji not in {THUMBS_UP, THUMBS_DOWN}:
        return
    suggestion = fetch_one(
        """
        SELECT suggestion_id, week_id
        FROM suggestions
        WHERE suggestion_message_id = %s
        """,
        (payload.message_id,),
    )
    if not suggestion:
        return
    vote = 1 if emoji == THUMBS_UP else -1
    execute(
        """
        INSERT INTO votes (week_id, suggestion_id, user_id, vote)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (week_id, suggestion_id, user_id) DO UPDATE SET
            vote = EXCLUDED.vote
        """,
        (suggestion["week_id"], suggestion["suggestion_id"], payload.user_id, vote),
    )


@client.event
async def on_raw_reaction_remove(payload: discord.RawReactionActionEvent) -> None:
    if not client.user:
        return
    emoji = str(payload.emoji)
    if emoji not in {THUMBS_UP, THUMBS_DOWN}:
        return
    suggestion = fetch_one(
        """
        SELECT suggestion_id, week_id
        FROM suggestions
        WHERE suggestion_message_id = %s
        """,
        (payload.message_id,),
    )
    if not suggestion:
        return
    vote = 1 if emoji == THUMBS_UP else -1
    execute(
        """
        DELETE FROM votes
        WHERE week_id = %s AND suggestion_id = %s AND user_id = %s AND vote = %s
        """,
        (suggestion["week_id"], suggestion["suggestion_id"], payload.user_id, vote),
    )


@tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
    if isinstance(error, app_commands.CheckFailure):
        message = str(error) or "You do not have permission to use that command."
    else:
        detail = error
        if isinstance(error, app_commands.CommandInvokeError) and error.original:
            detail = error.original
        _log_exception("App command error", detail)
        message = f"Error: {detail.__class__.__name__}: {detail}. Check logs for details."
    if interaction.response.is_done():
        await interaction.followup.send(message, ephemeral=True)
    else:
        await interaction.response.send_message(message, ephemeral=True)


def main() -> None:
    require_env(SETTINGS.discord_token, "DISCORD_TOKEN")
    require_env(SETTINGS.database_url, "DATABASE_URL")
    client.run(SETTINGS.discord_token)


if __name__ == "__main__":
    main()
