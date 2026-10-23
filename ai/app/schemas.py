"""Pydantic models for structured posting extraction."""

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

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


def _is_named_object(item: object) -> bool:
    return (
        isinstance(item, dict) and isinstance(item.get("name"), str) and bool(item["name"].strip())
    )


def salvage_extraction(text: str) -> str | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    for key in ("required_skills", "preferred_skills"):
        if isinstance(data.get(key), list):
            data[key] = [item for item in data[key] if _is_named_object(item)]
    try:
        return PostingExtraction.model_validate(data).model_dump_json()
    except ValidationError:
        return None
