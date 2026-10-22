"""Live provider tests. Skipped unless run with: pytest -m live"""

from pathlib import Path

import pytest

from app.config import get_settings
from app.extract import extract
from app.llm import get_provider

FIXTURE = Path(__file__).parent / "fixtures" / "sample_posting.txt"


@pytest.mark.live
@pytest.mark.parametrize("provider_name", ["groq", "ollama"])
def test_live_extraction(provider_name):
    provider = get_provider(provider_name, get_settings())
    run = extract(FIXTURE.read_text(), provider)

    names = {s.name for s in run.extraction.required_skills}
    assert "Python" in names
    assert run.extraction.role_type == "backend"
    assert run.latency_ms > 0
