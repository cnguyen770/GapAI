"""Pydantic models for structured posting extraction."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

Degree = Literal["none", "bachelors", "masters", "phd", "unspecified"]
Clearance = Literal["none", "ability_to_obtain", "active_required", "unspecified"]
RoleType = Literal[
    "backend",
    "frontend",
    "fullstack",
    "ml_ai",
    "data",
    "devops_infra",
    "embedded_systems",
    "qa_test",
    "other",
]


class Skill(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    evidence: str


class PostingExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    required_skills: list[Skill]
    preferred_skills: list[Skill]
    min_years_experience: int | None
    degree: Degree
    clearance: Clearance
    role_type: RoleType


def extraction_json_schema() -> dict:
    return PostingExtraction.model_json_schema()
