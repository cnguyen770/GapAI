"""Skill-name normalization and dedupe."""

import re

from app.schemas import PostingExtraction, Skill

CANONICAL_SKILLS: dict[str, tuple[str, ...]] = {
    "Python": ("py", "python3"),
    "Java": (),
    "JavaScript": ("js", "es6", "ecmascript"),
    "TypeScript": ("ts",),
    "Go": ("golang",),
    "Rust": (),
    "C": (),
    "C++": ("cpp",),
    "C#": ("csharp", "c sharp"),
    "Ruby": (),
    "PHP": (),
    "Kotlin": (),
    "Swift": (),
    "Scala": (),
    "R": (),
    "SQL": (),
    "Bash": ("shell scripting", "bash scripting"),
    "Elixir": (),
    "Objective-C": ("objective c", "objc"),
    "MATLAB": (),
    "Django": (),
    "Flask": (),
    "FastAPI": ("fast api",),
    "Spring": (),
    "Spring Boot": ("springboot",),
    "Node.js": ("node", "nodejs"),
    "Express": ("express.js", "expressjs"),
    "NestJS": ("nest.js",),
    "Ruby on Rails": ("rails", "ror"),
    "Laravel": (),
    ".NET": ("dotnet", ".net core", "dotnet core"),
    "ASP.NET": ("asp.net core",),
    "GraphQL": (),
    "gRPC": (),
    "REST APIs": (
        "rest",
        "restful",
        "rest api",
        "restful api",
        "restful apis",
        "restful services",
    ),
    "Microservices": ("microservice", "microservices architecture"),
    "React": ("reactjs", "react.js"),
    "React Native": (),
    "Angular": ("angularjs",),
    "Vue.js": ("vue", "vuejs"),
    "Svelte": (),
    "Next.js": ("nextjs",),
    "Redux": (),
    "HTML": ("html5",),
    "CSS": ("css3",),
    "Sass": ("scss",),
    "Tailwind CSS": ("tailwind", "tailwindcss"),
    "Webpack": (),
    "Vite": (),
    "jQuery": (),
    "Flutter": (),
    "PostgreSQL": ("postgres", "psql"),
    "MySQL": (),
    "SQLite": (),
    "SQL Server": ("mssql", "microsoft sql server"),
    "Oracle Database": ("oracle db",),
    "MongoDB": ("mongo",),
    "Redis": (),
    "Cassandra": ("apache cassandra",),
    "DynamoDB": ("dynamo db",),
    "Elasticsearch": ("elastic search",),
    "Snowflake": (),
    "BigQuery": ("big query",),
    "Redshift": ("amazon redshift",),
    "Kafka": ("apache kafka",),
    "RabbitMQ": (),
    "AWS": ("amazon web services",),
    "GCP": ("google cloud", "google cloud platform"),
    "Azure": ("microsoft azure",),
    "Cloud": (),
    "AWS Lambda": ("lambda",),
    "Amazon S3": ("s3",),
    "Amazon EC2": ("ec2",),
    "Docker": (),
    "Kubernetes": ("k8s",),
    "Helm": (),
    "Terraform": (),
    "Ansible": (),
    "Linux": (),
    "Git": (),
    "GitHub Actions": (),
    "GitLab CI": ("gitlab ci/cd",),
    "Jenkins": (),
    "CI/CD": (
        "cicd",
        "ci cd",
        "continuous integration",
        "continuous delivery",
        "continuous deployment",
    ),
    "Prometheus": (),
    "Grafana": (),
    "Datadog": (),
    "Nginx": (),
    "Serverless": (),
    "Spark": ("apache spark",),
    "PySpark": (),
    "Hadoop": ("apache hadoop",),
    "Airflow": ("apache airflow",),
    "dbt": (),
    "Databricks": (),
    "Pandas": (),
    "NumPy": (),
    "ETL": (),
    "Tableau": (),
    "Power BI": ("powerbi",),
    "Looker": (),
    "Machine Learning": ("ml",),
    "Deep Learning": (),
    "PyTorch": ("torch",),
    "TensorFlow": (),
    "Keras": (),
    "scikit-learn": ("sklearn", "scikit learn"),
    "XGBoost": (),
    "Hugging Face": ("huggingface",),
    "LLMs": ("llm", "large language model", "large language models"),
    "NLP": ("natural language processing",),
    "Computer Vision": (),
    "MLOps": (),
    "LangChain": (),
    "RAG": ("retrieval-augmented generation", "retrieval augmented generation"),
    "CUDA": (),
    "Jupyter": (),
    "OpenCV": (),
    "Unit testing": ("unit test", "unit tests"),
    "Integration testing": ("integration test", "integration tests"),
    "TDD": ("test-driven development", "test driven development"),
    "Selenium": (),
    "Cypress": (),
    "Playwright": (),
    "Jest": (),
    "pytest": (),
    "JUnit": (),
    "Agile": (),
    "Scrum": (),
    "Embedded C": (),
    "RTOS": (),
    "Embedded Linux": (),
    "FPGA": (),
    "Verilog": (),
    "VHDL": (),
}

SKILL_ALIASES: dict[str, str] = {
    alias.lower(): canonical
    for canonical, aliases in CANONICAL_SKILLS.items()
    for alias in (canonical, *aliases)
}

CASE_SENSITIVE_ALIASES: dict[str, str] = {
    "go": "Go",
    "rest": "REST",
    "rust": "Rust",
    "swift": "Swift",
    "spark": "Spark",
    "spring": "Spring",
    "express": "Express",
    "flask": "Flask",
    "node": "Node",
    "react": "React",
    "vue": "Vue",
    "rails": "Rails",
    "helm": "Helm",
    "jest": "Jest",
    "lambda": "Lambda",
    "ml": "ML",
    "c": "C",
    "r": "R",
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


def _alias_pattern(alias: str) -> re.Pattern[str]:
    exact = CASE_SENSITIVE_ALIASES.get(alias)
    term = r"\s+".join(re.escape(part) for part in (exact or alias).split())
    flags = 0 if exact else re.IGNORECASE
    return re.compile(rf"(?<![\w.+#]){term}(?![\w+#&]|\.\w)", flags)


_DRAFT_PATTERNS = [
    (SKILL_ALIASES[alias], _alias_pattern(alias))
    for alias in sorted(SKILL_ALIASES, key=len, reverse=True)
]


def find_skills(text: str) -> list[str]:
    hits: list[tuple[int, str]] = []
    masked = text
    for canonical, pattern in _DRAFT_PATTERNS:
        for match in pattern.finditer(masked):
            hits.append((match.start(), canonical))
        masked = pattern.sub(lambda m: " " * len(m.group()), masked)
    found: list[str] = []
    for _, canonical in sorted(hits):
        if canonical not in found:
            found.append(canonical)
    return found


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
