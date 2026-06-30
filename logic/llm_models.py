from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field, ConfigDict


class PlayerRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_players: int = Field(..., ge=1, le=32)
    max_players: int = Field(..., ge=1, le=32)


class Constraints(BaseModel):
    model_config = ConfigDict(extra="forbid")

    players: Optional[PlayerRange] = None
    mood: List[str] = Field(default_factory=list)
    session_length_minutes: Optional[int] = Field(default=None, ge=10, le=600)
    avoid: List[str] = Field(default_factory=list)


class SuggestionConstraint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    suggestion_id: int
    constraints: Constraints


class PreferenceProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferred_moods: List[str] = Field(default_factory=list)
    preferred_genres: List[str] = Field(default_factory=list)
    avoid: List[str] = Field(default_factory=list)
    player_count: Optional[PlayerRange] = None
    session_length_minutes: Optional[int] = Field(default=None, ge=10, le=600)


class PollJson(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=5, max_length=200)
    options: List[str] = Field(..., min_length=2, max_length=4)


class VarietyConstraints(BaseModel):
    model_config = ConfigDict(extra="forbid")

    avoid_repeats: List[str] = Field(default_factory=list)
    explore: List[str] = Field(default_factory=list)


class WeeklyIntelligencePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    constraints_per_suggestion: List[SuggestionConstraint]
    preference_profile: PreferenceProfile
    variety_constraints: VarietyConstraints
    poll_json: Optional[PollJson] = None
    discovery_queries: List[str] = Field(default_factory=list, max_length=8)


class PickParseResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    constraints: Constraints


class DisambiguationQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(..., min_length=5, max_length=200)
