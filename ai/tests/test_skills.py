from collections import Counter

import pytest

from app.skills import CANONICAL_SKILLS, find_skills, normalize_skill_name


@pytest.mark.parametrize(
    "raw,canonical",
    [
        ("code reviews", "Code Review"),
        ("code-review", "Code Review"),
        ("data structure", "Data Structures"),
        ("source control", "Version Control"),
        ("generative AI", "GenAI"),
        ("fine tuning", "Fine-tuning"),
        ("LLM evals", "LLM Evaluation"),
        ("copilot", "GitHub Copilot"),
        ("claude-code", "Claude Code"),
        ("IaC", "Infrastructure as Code"),
        ("test automation", "Automated testing"),
        ("websocket", "WebSockets"),
        ("pubsub", "Pub/Sub"),
        ("protobuf", "Protocol Buffers"),
        ("OAuth2", "OAuth 2.0"),
        ("OIDC", "OpenID Connect"),
        ("single sign-on", "SSO"),
        ("Apache Flink", "Flink"),
        ("duck db", "DuckDB"),
        ("yml", "YAML"),
        ("gtest", "GoogleTest"),
        ("ros2", "ROS 2"),
        ("elastic stack", "ELK Stack"),
        ("travis", "Travis CI"),
        ("ASan", "Sanitizers"),
        ("UART", "Serial"),
        ("Office 365", "Microsoft Office"),
        ("DSP", "Signal Processing"),
        ("model-based systems engineering", "MBSE"),
        ("perf", "perf"),
        ("unittest", "unittest"),
    ],
)
def test_new_aliases_normalize(raw, canonical):
    assert normalize_skill_name(raw) == canonical


def test_no_alias_maps_to_two_canonical_names():
    aliases = Counter(
        alias.lower()
        for canonical, extra in CANONICAL_SKILLS.items()
        for alias in (canonical, *extra)
    )
    assert [alias for alias, count in aliases.items() if count > 1] == []


def test_find_skills_case_sensitive_common_words():
    text = "Move the cursor, ray tracing, serial number. Use Ray, Cursor and Serial (UART)."
    assert find_skills(text) == ["Ray", "Cursor", "Serial"]


@pytest.mark.parametrize(
    "raw,canonical",
    [
        ("CI/CD pipelines", "CI/CD"),
        ("Agile methodologies", "Agile"),
        ("OWASP guidelines", "OWASP"),
        ("FPGA programming", "FPGA"),
        ("AWS infrastructure", "AWS"),
        ("unit testing frameworks", "Unit testing"),
        ("cloud platforms", "Cloud"),
        ("cloud environments", "Cloud"),
        ("Scrum practices", "Scrum"),
        ("Spring framework", "Spring"),
        ("Docker tooling", "Docker"),
        ("Linux systems", "Linux"),
    ],
)
def test_generic_suffix_is_stripped_when_remainder_is_canonical(raw, canonical):
    assert normalize_skill_name(raw) == canonical


@pytest.mark.parametrize(
    "name",
    [
        "data engineering tools",
        "relational databases",
        "observability platforms",
        "Data Pipelines",
        "Embedded Systems",
        "Robot Framework",
        "GPU Programming",
    ],
)
def test_generic_suffix_is_kept_otherwise(name):
    assert normalize_skill_name(name) == name


@pytest.mark.parametrize(
    "raw,canonical",
    [
        ("CI systems", "CI/CD"),
        ("continuous integration", "CI/CD"),
        ("Selenium WebDriver", "Selenium"),
        ("RESTful APIs", "REST APIs"),
        ("RESTful API design", "REST APIs"),
        ("REST API design", "REST APIs"),
        ("AI-assisted development tools", "AI Coding Tools"),
        ("AI development tools", "AI Coding Tools"),
        ("AI coding assistants", "AI Coding Tools"),
        ("AI-powered coding assistants", "AI Coding Tools"),
        ("code assistants", "AI Coding Tools"),
        ("Agents", "AI Agents"),
        ("LLM agents", "AI Agents"),
        ("LLM evaluation pipelines", "LLM Evaluation"),
        ("LLM evals", "LLM Evaluation"),
        ("retrieval and vector search", "Vector Search"),
        ("vector databases", "Vector Search"),
        ("applied machine learning", "Machine Learning"),
        ("ML", "Machine Learning"),
        ("enterprise SSO", "SSO"),
        ("DevOps practices", "DevOps"),
    ],
)
def test_baseline_aliases(raw, canonical):
    assert normalize_skill_name(raw) == canonical
