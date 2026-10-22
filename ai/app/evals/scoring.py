from collections import Counter
from dataclasses import dataclass, field

from app.evals.labels import Label
from app.schemas import PostingExtraction
from app.skills import normalize_skill_name

FIELDS = ("min_years_experience", "degree", "clearance", "role_type")
REQUIRED = "required"
PREFERRED = "preferred"
PER_SKILL_MIN_SUPPORT = 3


@dataclass
class Counts:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    def add(self, other: "Counts") -> None:
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn

    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None

    def f1(self) -> float | None:
        denominator = 2 * self.tp + self.fp + self.fn
        return 2 * self.tp / denominator if denominator else None


@dataclass
class PostingScore:
    id: str
    skill: Counts
    strict: Counts
    category_correct: int
    category_total: int
    fields: dict[str, bool]
    gold_skills: set[str]
    predicted_skills: set[str]
    false_positives: list[str]
    false_negatives: list[str]
    category_mismatches: list[dict]
    field_mismatches: dict[str, dict]


@dataclass
class RunScore:
    metrics: dict[str, float | None]
    per_skill: dict[str, dict]
    postings: list[PostingScore] = field(default_factory=list)


def skill_categories(required: list[str], preferred: list[str]) -> dict[str, str]:
    categories: dict[str, str] = {}
    for category, names in ((REQUIRED, required), (PREFERRED, preferred)):
        for name in names:
            canonical = normalize_skill_name(name)
            categories.setdefault(canonical.lower(), category)
    return categories


def _display_names(*groups: list[str]) -> dict[str, str]:
    names: dict[str, str] = {}
    for group in groups:
        for name in group:
            canonical = normalize_skill_name(name)
            names.setdefault(canonical.lower(), canonical)
    return names


def score_posting(label: Label, extraction: PostingExtraction | None) -> PostingScore:
    predicted_required = [s.name for s in extraction.required_skills] if extraction else []
    predicted_preferred = [s.name for s in extraction.preferred_skills] if extraction else []
    gold = skill_categories(label.required_skills, label.preferred_skills)
    predicted = skill_categories(predicted_required, predicted_preferred)
    display = _display_names(
        label.required_skills, label.preferred_skills, predicted_required, predicted_preferred
    )

    gold_keys = set(gold)
    predicted_keys = set(predicted)
    both = gold_keys & predicted_keys
    skill = Counts(
        tp=len(both), fp=len(predicted_keys - gold_keys), fn=len(gold_keys - predicted_keys)
    )

    gold_pairs = set(gold.items())
    predicted_pairs = set(predicted.items())
    strict = Counts(
        tp=len(gold_pairs & predicted_pairs),
        fp=len(predicted_pairs - gold_pairs),
        fn=len(gold_pairs - predicted_pairs),
    )

    category_mismatches = [
        {"skill": display[key], "expected": gold[key], "predicted": predicted[key]}
        for key in sorted(both)
        if gold[key] != predicted[key]
    ]

    fields: dict[str, bool] = {}
    field_mismatches: dict[str, dict] = {}
    for name in FIELDS:
        expected = getattr(label, name)
        actual = getattr(extraction, name) if extraction else None
        fields[name] = extraction is not None and expected == actual
        if not fields[name]:
            field_mismatches[name] = {"expected": expected, "predicted": actual}

    return PostingScore(
        id=label.id,
        skill=skill,
        strict=strict,
        category_correct=len(both) - len(category_mismatches),
        category_total=len(both),
        fields=fields,
        gold_skills={display[key] for key in gold_keys},
        predicted_skills={display[key] for key in predicted_keys},
        false_positives=sorted(display[key] for key in predicted_keys - gold_keys),
        false_negatives=sorted(display[key] for key in gold_keys - predicted_keys),
        category_mismatches=category_mismatches,
        field_mismatches=field_mismatches,
    )


def per_skill_scores(postings: list[PostingScore]) -> dict[str, dict]:
    support = Counter(name for posting in postings for name in posting.gold_skills)
    scores: dict[str, dict] = {}
    for name, count in sorted(support.items()):
        if count < PER_SKILL_MIN_SUPPORT:
            continue
        counts = Counts()
        for posting in postings:
            in_gold = name in posting.gold_skills
            in_predicted = name in posting.predicted_skills
            counts.tp += in_gold and in_predicted
            counts.fp += in_predicted and not in_gold
            counts.fn += in_gold and not in_predicted
        scores[name] = {
            "support": count,
            "precision": counts.precision(),
            "recall": counts.recall(),
        }
    return scores


def score_run(pairs: list[tuple[Label, PostingExtraction | None]]) -> RunScore:
    postings = [score_posting(label, extraction) for label, extraction in pairs]
    skill = Counts()
    strict = Counts()
    for posting in postings:
        skill.add(posting.skill)
        strict.add(posting.strict)
    category_total = sum(posting.category_total for posting in postings)
    category_correct = sum(posting.category_correct for posting in postings)

    metrics: dict[str, float | None] = {
        "skill_precision": skill.precision(),
        "skill_recall": skill.recall(),
        "skill_f1": skill.f1(),
        "strict_precision": strict.precision(),
        "strict_recall": strict.recall(),
        "strict_f1": strict.f1(),
        "category_accuracy": category_correct / category_total if category_total else None,
    }
    for name in FIELDS:
        correct = sum(posting.fields[name] for posting in postings)
        metrics[f"{name}_accuracy"] = correct / len(postings) if postings else None

    return RunScore(metrics=metrics, per_skill=per_skill_scores(postings), postings=postings)


def summarize(values: list[float | None]) -> dict[str, float] | None:
    present = [value for value in values if value is not None]
    if not present:
        return None
    return {"mean": sum(present) / len(present), "min": min(present), "max": max(present)}
