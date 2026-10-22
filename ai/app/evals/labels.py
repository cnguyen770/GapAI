import random
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from app.config import REPO_ROOT
from app.schemas import Clearance, Degree, RoleType
from app.skills import SKILL_ALIASES, normalize_skill_name

EVALS_DIR = REPO_ROOT / "evals"
CACHE_DIR = REPO_ROOT / ".cache"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

Split = Literal["dev", "heldout"]
Status = Literal["draft", "done"]


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    company: str
    role: str
    source_url: str | None
    split: Split | None
    status: Status
    required_skills: list[str]
    preferred_skills: list[str]
    min_years_experience: int | None
    degree: Degree
    clearance: Clearance
    role_type: RoleType | None
    notes: str | None


class SplitError(ValueError):
    pass


def labels_dir(evals_dir: Path) -> Path:
    return evals_dir / "labels"


def postings_dir(evals_dir: Path) -> Path:
    return evals_dir / "postings"


def label_path(evals_dir: Path, posting_id: str) -> Path:
    return labels_dir(evals_dir) / f"{posting_id}.json"


def posting_path(evals_dir: Path, posting_id: str) -> Path:
    return postings_dir(evals_dir) / f"{posting_id}.txt"


def read_posting(evals_dir: Path, posting_id: str) -> str:
    return posting_path(evals_dir, posting_id).read_text(encoding="utf-8")


def load_label(path: Path) -> Label:
    return Label.model_validate_json(path.read_text(encoding="utf-8"))


def load_labels(evals_dir: Path) -> list[Label]:
    paths = sorted(labels_dir(evals_dir).glob("*.json"))
    return [load_label(path) for path in paths]


def save_label(evals_dir: Path, label: Label) -> Path:
    path = label_path(evals_dir, label.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(label.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


def check_label_file(evals_dir: Path, path: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        label = load_label(path)
    except (ValidationError, ValueError) as exc:
        return [f"{path.name}: invalid label: {exc}"], warnings

    prefix = f"{path.name}:"
    if label.id != path.stem:
        errors.append(f"{prefix} id {label.id!r} does not match file name")
    if not ID_RE.match(label.id):
        errors.append(f"{prefix} id {label.id!r} must be lowercase letters, digits, - or _")
    if not posting_path(evals_dir, path.stem).exists():
        errors.append(f"{prefix} posting text evals/postings/{path.stem}.txt is missing")
    if label.min_years_experience is not None and label.min_years_experience < 0:
        errors.append(f"{prefix} min_years_experience must be >= 0")
    if label.status == "done" and label.role_type is None:
        errors.append(f"{prefix} role_type must be set when status is done")
    if label.split is not None and label.status != "done":
        warnings.append(f"{prefix} has split {label.split!r} but status is {label.status!r}")

    seen: dict[str, str] = {}
    for category in ("required_skills", "preferred_skills"):
        for name in getattr(label, category):
            canonical = normalize_skill_name(name)
            if not name.strip():
                errors.append(f"{prefix} empty skill name in {category}")
                continue
            if canonical != name:
                errors.append(
                    f"{prefix} {name!r} in {category} is not canonical; use {canonical!r}"
                )
            elif canonical.lower() not in SKILL_ALIASES:
                warnings.append(
                    f"{prefix} {name!r} in {category} is not in the alias map (app/skills.py)"
                )
            key = canonical.lower()
            if key in seen:
                errors.append(f"{prefix} {canonical!r} is listed twice ({seen[key]}, {category})")
            else:
                seen[key] = category
    return errors, warnings


def check_labels(evals_dir: Path) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    label_ids = set()
    for path in sorted(labels_dir(evals_dir).glob("*.json")):
        label_ids.add(path.stem)
        file_errors, file_warnings = check_label_file(evals_dir, path)
        errors.extend(file_errors)
        warnings.extend(file_warnings)
    for path in sorted(postings_dir(evals_dir).glob("*.txt")):
        if path.stem not in label_ids:
            warnings.append(f"{path.name}: posting has no label file")
    return errors, warnings


def assign_splits(labels: list[Label], heldout: int, seed: int) -> list[Label]:
    current = [label for label in labels if label.split == "heldout"]
    if heldout < len(current):
        raise SplitError(
            f"{len(current)} postings are already heldout; refusing to move any of them "
            f"(asked for {heldout})"
        )
    unassigned = sorted(
        (label for label in labels if label.status == "done" and label.split is None),
        key=lambda label: label.id,
    )
    needed = heldout - len(current)
    if needed > len(unassigned):
        raise SplitError(
            f"need {needed} more heldout postings but only {len(unassigned)} done postings "
            "have no split yet"
        )
    picked = {label.id for label in random.Random(seed).sample(unassigned, needed)}

    changed: list[Label] = []
    for label in labels:
        if label.status != "done" or label.split == "heldout":
            continue
        split = "heldout" if label.id in picked else "dev"
        if label.split != split:
            changed.append(label.model_copy(update={"split": split}))
    return changed
