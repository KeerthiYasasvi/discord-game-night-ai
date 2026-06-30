# Setup

## Prerequisites

- Python 3 and `pip`
- PostgreSQL instance reachable through `DATABASE_URL`
- Discord bot token
- RAWG API key
- OpenAI API key

## Local Development

1. Create a virtual environment and install dependencies.
	`python -m venv .venv`
	`.venv\Scripts\activate`
	`pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and fill in the required values locally.
3. Initialize the database schema.
	`python init_db.py`
	Optional seed data: `python init_db.py --seed`
4. Run the bot locally.
	`python bot.py`
5. Run the weekly jobs manually when needed.
	`python jobs/weekly_intelligence.py`
	`python jobs/weekly_publish.py`

## Configuration

- Required environment variable names:
  `DATABASE_URL`
  `DISCORD_TOKEN`
  `RAWG_API_KEY`
  `OPENAI_API_KEY`
  `GUILD_ID`
  `ALLOWED_CHANNEL_ID`
  `ANNOUNCE_CHANNEL_ID`
  `OPENAI_MODEL`
- Do not commit secret values.
