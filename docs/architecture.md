# Architecture

## Overview

discord-game-bot is a Discord-based weekly multiplayer game recommendation
system. Community members suggest games and vote through Discord, the project
stores state in PostgreSQL, and a weekly batch step uses OpenAI structured
output plus local ranking logic to publish candidate games and a final winner.

## Main Components

### Discord Bot Runtime

- `bot.py` handles slash commands, reaction events, command sync, and the user
	facing recommendation flow.
- Main commands include `/suggest`, `/pick`, `/pick_text`, `/feedback`, and
	`/admin_add_game`.

### Database Layer

- `db.py` wraps PostgreSQL access.
- `schema_postgres.sql` defines the durable state for weeks, games,
	suggestions, votes, feedback, weekly intelligence, recommendations, and the
	weekly winner.

### Weekly Batch Jobs

- `jobs/weekly_intelligence.py` assembles the current week's suggestions,
	votes, feedback, and recent history, then asks OpenAI for structured weekly
	intelligence.
- `jobs/weekly_publish.py` ranks candidate games, posts the weekly poll to
	Discord, and can finalize the winner from emoji reactions.

### Ranking and Constraint Logic

- `logic/ranking.py` scores games using genres, mood tags, session length,
	player count, and variety penalties.
- `logic/baselines.py`, `logic/eligibility.py`, and `logic/llm_models.py`
	support constraint parsing, weekly boundaries, and structured model output.

### External Service Clients

- `services/openai_client.py` handles structured OpenAI calls and response
	caching.
- `services/rawg_client.py` handles game search and metadata retrieval from
	RAWG.

## Workflow

### During the Week

1. Members suggest a game through `/suggest`.
2. The bot resolves the game against the local catalog and posts a suggestion
	 message with reactions.
3. Reaction events are recorded as votes for that week's suggestion set.
4. Members can also submit `/feedback` to influence the next weekly pass.

### Weekly Intelligence Pass

1. `jobs/weekly_intelligence.py` loads suggestions, votes, feedback, prior
	 history, and the last winner.
2. OpenAI is asked to return structured constraints, a preference profile,
	 variety rules, poll content, and discovery queries.
3. The result is stored in `weekly_intelligence` and cached by input hash.

### Weekly Publish Pass

1. `jobs/weekly_publish.py` combines the weekly intelligence output with the
	 local game catalog.
2. The ranking layer produces the top candidates.
3. The bot posts candidate games and a poll to Discord.
4. A finalize run counts reactions and stores the winning game.

## External Dependencies

- Discord API through `discord.py`
- PostgreSQL through `psycopg[binary]`
- OpenAI API for weekly preference synthesis
- RAWG API for game search and metadata
- `pydantic` for structured LLM schemas
- `python-dotenv` for configuration loading
- `requests` for HTTP access to RAWG

## Decisions

- Use weekly batched intelligence instead of an LLM call for every user action.
- Keep game metadata in a local PostgreSQL catalog so ranking can run against
	cached data.
- Use Discord reactions as the main voting surface to keep the UX inside the
	community's existing workflow.
- Cache OpenAI responses by model, prompt version, and input hash to reduce
	repeated work across identical weekly inputs.
