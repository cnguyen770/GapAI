import json
import re

import pytest

from app import extract as extract_cli
from app.evals import run as run_cli
from app.evals.cache import cache_key
from app.extract import extract
from app.llm.base import LLMResponse, ProviderStats
from app.prompts import (
    EXTRACTION_SYSTEM_PROMPT_V1,
    EXTRACTION_SYSTEM_PROMPT_V2,
    PROMPT_VERSION,
    PROMPT_VERSIONS,
    extraction_system_prompt,
)
from app.schemas import PostingExtraction
from tests.test_evals import POSTING, make_label, write_posting

GOOD_REPLY = json.dumps(
    {
        "required_skills": [{"name": "Python", "evidence": "Python"}],
        "preferred_skills": [],
        "min_years_experience": 2,
        "degree": "bachelors",
        "clearance": "none",
        "role_type": "backend",
    }
)


class RecordingProvider:
    name = "fake"
    model = "fake/model:1"

    def __init__(self):
        self.system_prompts: list[str] = []
        self.stats = ProviderStats()

    def complete_json(self, system_prompt, user_prompt, json_schema):
        self.system_prompts.append(system_prompt)
        return LLMResponse(text=GOOD_REPLY, provider=self.name, model=self.model, latency_ms=10)


def _worked_example() -> tuple[str, dict]:
    posting = re.search(r"<<<\n(.*?)\n>>>", EXTRACTION_SYSTEM_PROMPT_V2, re.DOTALL).group(1)
    output = re.search(
        r"Expected output:\n(\{.*?\})\nWhy:", EXTRACTION_SYSTEM_PROMPT_V2, re.DOTALL
    ).group(1)
    return posting, json.loads(output)


def test_default_prompt_version_is_v2():
    assert PROMPT_VERSION == "v2"
    assert PROMPT_VERSIONS == ("v1", "v2")


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_both_prompt_versions_build(version):
    prompt = extraction_system_prompt(version)
    assert prompt.startswith("You extract structured requirements from a job posting.")
    assert len(prompt) > 500


def test_prompt_versions_differ_and_v1_is_kept():
    assert extraction_system_prompt("v1") == EXTRACTION_SYSTEM_PROMPT_V1
    assert extraction_system_prompt("v2") == EXTRACTION_SYSTEM_PROMPT_V2
    assert EXTRACTION_SYSTEM_PROMPT_V1 != EXTRACTION_SYSTEM_PROMPT_V2
    assert '"unspecified".' in EXTRACTION_SYSTEM_PROMPT_V1


def test_unknown_prompt_version_raises():
    with pytest.raises(ValueError, match="unknown prompt version 'v9'"):
        extraction_system_prompt("v9")


def test_cache_key_differs_by_prompt_version():
    keys = {cache_key("groq", "openai/gpt-oss-20b", v, POSTING, 1) for v in PROMPT_VERSIONS}
    assert len(keys) == 2


def test_v2_prompt_has_short_name_and_tech_stack_rules():
    prompt = " ".join(EXTRACTION_SYSTEM_PROMPT_V2.split())
    assert "1 to 4 words" in prompt
    assert 'Never a sentence or phrase like "Experience with React"' in prompt
    assert 'anything named only in a tech stack or "our stack" section' in prompt
    assert 'clearance: not mentioned -> "none"' in prompt
    assert "ITAR or export-control eligibility is not a clearance" in prompt


def test_v2_worked_example_is_valid_and_quotes_its_posting():
    posting, output = _worked_example()
    extraction = PostingExtraction.model_validate(output)
    for skill in extraction.required_skills + extraction.preferred_skills:
        assert skill.evidence in posting
        assert 1 <= len(skill.name.split()) <= 4
    assert extraction.min_years_experience == 2
    assert extraction.clearance == "none"


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_extract_sends_selected_system_prompt(version):
    provider = RecordingProvider()
    run = extract(POSTING, provider, version)
    assert provider.system_prompts == [extraction_system_prompt(version)]
    assert run.prompt_version == version


def test_extract_cli_prompt_version_flag(tmp_path, monkeypatch, capsys):
    posting = tmp_path / "posting.txt"
    posting.write_text(POSTING)
    provider = RecordingProvider()
    monkeypatch.setattr(extract_cli, "get_provider", lambda name, settings: provider)
    monkeypatch.setattr(extract_cli, "get_settings", lambda: None)

    assert extract_cli.main([str(posting), "--prompt-version", "v1"]) == 0
    assert "prompt_version: v1" in capsys.readouterr().err
    assert extract_cli.main([str(posting)]) == 0
    assert "prompt_version: v2" in capsys.readouterr().err
    assert provider.system_prompts == [EXTRACTION_SYSTEM_PROMPT_V1, EXTRACTION_SYSTEM_PROMPT_V2]


def test_eval_run_caches_each_prompt_version_separately(tmp_path):
    evals_dir = tmp_path / "evals"
    write_posting(evals_dir, make_label("p1"))
    provider = RecordingProvider()
    kwargs = {"evals_dir": evals_dir, "cache_dir": tmp_path / "cache", "provider": provider}
    argv = ["--provider", "groq", "--runs", "1"]

    assert run_cli.main([*argv, "--prompt-version", "v1"], **kwargs) == 0
    assert run_cli.main([*argv, "--prompt-version", "v1"], **kwargs) == 0
    assert run_cli.main(argv, **kwargs) == 0
    assert provider.system_prompts == [EXTRACTION_SYSTEM_PROMPT_V1, EXTRACTION_SYSTEM_PROMPT_V2]

    results = sorted((evals_dir / "results").glob("*.json"))
    versions = sorted(json.loads(path.read_text())["prompt_version"] for path in results)
    assert set(versions) == {"v1", "v2"}
    assert any(path.name.endswith("_v2.json") for path in results)
