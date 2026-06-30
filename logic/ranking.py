from __future__ import annotations

import random
from typing import Iterable, Optional

from logic.baselines import MOOD_TAGS
from logic.llm_models import Constraints


def _normalize_tokens(values: Iterable[str]) -> set[str]:
    tokens = set()
    for value in values:
        if not value:
            continue
        tokens.add(value.strip().lower())
    return tokens


def _extract_metadata_tokens(metadata: dict) -> set[str]:
    tokens: set[str] = set()
    for key in ("genres", "tags"):
        for item in metadata.get(key, []) or []:
            name = item.get("name")
            if name:
                tokens.add(name.strip().lower())
    return tokens


def _score_game(
    game: dict,
    constraints: Constraints,
    preference_profile: Optional[dict],
    variety_constraints: Optional[dict],
    winner_tags: Optional[set[str]],
    winner_decay: float,
) -> float:
    metadata = game.get("metadata_json") or {}
    tokens = _extract_metadata_tokens(metadata)
    score = 0.0

    for mood in constraints.mood:
        mood_key = mood.strip().lower()
        tokens_to_match = MOOD_TAGS.get(mood_key, {mood_key})
        if tokens.intersection(tokens_to_match):
            score += 2.0

    for avoid in constraints.avoid:
        avoid_key = avoid.strip().lower()
        if avoid_key in tokens:
            score -= 3.0

    if constraints.session_length_minutes:
        if constraints.session_length_minutes <= 30 and "casual" in tokens:
            score += 1.0
        if constraints.session_length_minutes >= 90 and "strategy" in tokens:
            score += 1.0

    if preference_profile:
        for mood in preference_profile.get("preferred_moods", []) or []:
            mood_key = str(mood).strip().lower()
            tokens_to_match = MOOD_TAGS.get(mood_key, {mood_key})
            if tokens.intersection(tokens_to_match):
                score += 1.0

        for genre in preference_profile.get("preferred_genres", []) or []:
            genre_key = str(genre).strip().lower()
            if genre_key in tokens:
                score += 1.0

        for avoid in preference_profile.get("avoid", []) or []:
            avoid_key = str(avoid).strip().lower()
            if avoid_key in tokens:
                score -= 2.0

        pref_length = preference_profile.get("session_length_minutes")
        if pref_length:
            if pref_length <= 30 and "casual" in tokens:
                score += 0.5
            if pref_length >= 90 and "strategy" in tokens:
                score += 0.5

    if variety_constraints:
        for tag in variety_constraints.get("explore", []) or []:
            tag_key = str(tag).strip().lower()
            tokens_to_match = MOOD_TAGS.get(tag_key, {tag_key})
            if tokens.intersection(tokens_to_match):
                score += 0.6
        for tag in variety_constraints.get("avoid_repeats", []) or []:
            tag_key = str(tag).strip().lower()
            tokens_to_match = MOOD_TAGS.get(tag_key, {tag_key})
            if tokens.intersection(tokens_to_match):
                score -= 1.2

    if winner_tags:
        overlap = tokens.intersection(winner_tags)
        if overlap:
            score -= 0.7 * winner_decay * len(overlap)

    score += random.random() * 0.01
    return score


def rank_games(
    games: list[dict],
    constraints: Constraints,
    preference_profile: Optional[dict] = None,
    variety_constraints: Optional[dict] = None,
    winner_tags: Optional[set[str]] = None,
    winner_decay: float = 0.6,
    limit: int = 3,
) -> list[dict]:
    if not games:
        return []
    scored = [
        (game, _score_game(game, constraints, preference_profile, variety_constraints, winner_tags, winner_decay))
        for game in games
    ]
    scored.sort(key=lambda item: item[1], reverse=True)
    return [game for game, _score in scored[:limit]]
