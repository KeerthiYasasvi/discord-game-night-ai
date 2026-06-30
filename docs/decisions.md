# Decisions

## Decision Log

- Weekly intelligence is batched through `jobs/weekly_intelligence.py` instead
	of making an LLM call for every user interaction.
- PostgreSQL is the system of record for suggestions, votes, feedback, cached
	LLM output, weekly recommendations, and winners.
- RAWG-backed metadata is cached locally in the `games` table so ranking and
	publishing can operate against consistent structured data.
- Discord reactions are used for voting rather than a separate web UI, keeping
	the workflow inside the community's normal chat surface.
- OpenAI output is cached by input hash to avoid recomputing identical weekly
	payloads.
