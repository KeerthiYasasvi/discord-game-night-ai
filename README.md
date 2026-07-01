# Game recommender

A Discord bot that helps a community choose its next multiplayer game. Members
suggest games, vote with reactions, request recommendations, and provide
feedback. A weekly batch combines that activity with OpenAI-generated
preference signals and deterministic local ranking before publishing a poll.

The bot runs as a Python process and stores durable state in PostgreSQL. Game
metadata is resolved through the RAWG API.

## Features

- Slash commands for suggestions, constrained recommendations, free-text
  recommendations, feedback, and catalog administration
- Multiplayer-only eligibility checks
- Discord reaction voting
- Structured OpenAI output validated with Pydantic
- Cached model responses to avoid repeating identical weekly work
- Weekly candidate ranking, poll publishing, and winner finalization
- Optional channel restrictions and fast guild-scoped command registration

## How it works

1. Members use `/suggest` and vote on suggestion messages.
2. `/pick` or `/pick_text` ranks eligible catalog games for an immediate
   recommendation.
3. `jobs/weekly_intelligence.py` summarizes suggestions, votes, feedback, and
   recent winners in one structured model call.
4. `jobs/weekly_publish.py` combines that output with local ranking, posts the
   candidates, and later records the reaction winner.

## Prerequisites

- Python 3.10 or newer
- PostgreSQL
- A Discord application and bot token
- A [RAWG API key](https://rawg.io/apidocs)
- An [OpenAI API key](https://platform.openai.com/api-keys)

Discord's [official bot quickstart](https://docs.discord.com/developers/quick-start/getting-started)
explains how to create an application, obtain a bot token, configure an install
link, and install the bot in a test server. Keep all tokens out of source
control.

## Setup

1. Clone the repository and enter its directory.

   ```bash
   git clone https://github.com/KeerthiYasasvi/discord-game-night-ai.git
   cd discord-game-night-ai
   ```

2. Create and activate a virtual environment.

   Windows PowerShell:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   macOS or Linux:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

3. Install dependencies.

   ```bash
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```

4. Copy the example environment file and replace its dummy values.

   Windows PowerShell:

   ```powershell
   Copy-Item .env.example .env
   ```

   macOS or Linux:

   ```bash
   cp .env.example .env
   ```

5. Create an empty PostgreSQL database, set `DATABASE_URL` in `.env`, and
   initialize the schema.

   ```bash
   python init_db.py
   ```

   To add the included demonstration games:

   ```bash
   python init_db.py --seed
   ```

6. In the Discord Developer Portal, configure a server install with the
   `bot` and `applications.commands` scopes. Grant the bot permission to view
   channels, send messages, embed links, read message history, and add
   reactions. Then install it in your server.

7. Run the bot.

   ```bash
   python bot.py
   ```

The application syncs slash commands when it connects. Set `GUILD_ID` during
development to sync commands to one server; leave it empty for global command
registration.

## Configuration

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | Yes | PostgreSQL connection URL |
| `DISCORD_TOKEN` | Yes | Discord bot token |
| `RAWG_API_KEY` | For RAWG lookups | RAWG game metadata API key |
| `OPENAI_API_KEY` | For AI features/jobs | OpenAI API key |
| `GUILD_ID` | No | Server used for fast development command sync |
| `ALLOWED_CHANNEL_ID` | No | Restricts slash commands to one channel |
| `ANNOUNCE_CHANNEL_ID` | Weekly publish only | Poll destination; falls back to `ALLOWED_CHANNEL_ID` |
| `OPENAI_MODEL` | No | Model name; defaults to `gpt-4.1-mini` |

## Commands

| Command | Description |
| --- | --- |
| `/suggest` | Suggest a catalog game for the current week |
| `/pick` | Recommend a game using structured constraints |
| `/pick_text` | Recommend a game from a free-text request |
| `/feedback` | Store community feedback for the weekly pass |
| `/admin_add_game` | Add a catalog game; server administrator only |

## Weekly workflow

Run the intelligence job before publishing:

```bash
python jobs/weekly_intelligence.py
python jobs/weekly_publish.py
```

Finalize the winner from poll reactions:

```bash
python jobs/weekly_publish.py --finalize
```

Or finalize automatically once a recommendation is old enough:

```bash
python jobs/weekly_publish.py --auto-finalize-hours 24
```

Use Task Scheduler, cron, or another scheduler to automate these commands in a
long-running deployment.

## Project layout

```text
bot.py                       Discord client, slash commands, and reactions
config.py                    Environment-based settings
db.py                        PostgreSQL helpers
logic/                       Eligibility, schemas, and ranking
services/                    OpenAI and RAWG clients
jobs/                        Weekly intelligence and publishing jobs
schema_postgres.sql          Canonical database schema
seed_postgres.sql            Optional demonstration data
migrations/                  Plain SQL schema and seed migrations
docs/                        Architecture, setup, and decision notes
```

## Data and security

- `.env`, local databases, credentials, editor state, and Python environments
  are ignored by Git.
- `.env.example` contains only dummy values.
- Discord user IDs, votes, feedback, and message IDs are stored in your own
  PostgreSQL database. Review your community's privacy expectations before
  operating the bot.
- If a credential was ever committed or shared, revoke it at the provider;
  removing it from a later commit is not sufficient.

## Current scope

This is a self-hosted project. It does not include a container image,
deployment manifest, automated test suite, or hosted service. The included
seed data is for demonstration and should be adapted for your community.
