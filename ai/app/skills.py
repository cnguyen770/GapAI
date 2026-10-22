"""Skill-name normalization and dedupe."""

from app.schemas import PostingExtraction, Skill

SKILL_ALIASES: dict[str, str] = {
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "psql": "PostgreSQL",
    "js": "JavaScript",
    "javascript": "JavaScript",
    "ts": "TypeScript",
    "typescript": "TypeScript",
    "k8s": "Kubernetes",
    "kubernetes": "Kubernetes",
    "golang": "Go",
    "go": "Go",
    "aws": "AWS",
    "amazon web services": "AWS",
    "gcp": "GCP",
    "google cloud": "GCP",
    "google cloud platform": "GCP",
    "py": "Python",
    "python": "Python",
    "python3": "Python",
    "node": "Node.js",
    "nodejs": "Node.js",
    "node.js": "Node.js",
    "react": "React",
    "reactjs": "React",
    "react.js": "React",
    "c#": "C#",
    "csharp": "C#",
    "c sharp": "C#",
    ".net": ".NET",
    "dotnet": ".NET",
    "docker": "Docker",
    "redis": "Redis",
    "sql": "SQL",
}


def normalize_skill_name(name: str) -> str:
    cleaned = " ".join(name.split())
    return SKILL_ALIASES.get(cleaned.lower(), cleaned)


def skill_aliases(name: str) -> set[str]:
    """The canonical name plus every alias that maps to it, lowercased."""
    canonical = normalize_skill_name(name)
    terms = {canonical.lower(), " ".join(name.split()).lower()}
    terms.update(alias for alias, target in SKILL_ALIASES.items() if target == canonical)
    return terms


def _dedupe(skills: list[Skill], seen: set[str]) -> list[Skill]:
    out: list[Skill] = []
    for skill in skills:
        name = normalize_skill_name(skill.name)
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(Skill(name=name, evidence=skill.evidence))
    return out


def normalize_extraction(extraction: PostingExtraction) -> PostingExtraction:
    """Canonicalize names and dedupe; a skill in both lists stays only in required."""
    seen: set[str] = set()
    required = _dedupe(extraction.required_skills, seen)
    preferred = _dedupe(extraction.preferred_skills, seen)
    return extraction.model_copy(
        update={"required_skills": required, "preferred_skills": preferred}
    )
