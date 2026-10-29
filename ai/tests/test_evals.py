import json
from pathlib import Path

import pytest

from app.evals import label as label_cli
from app.evals import run as run_cli
from app.evals.cache import ResponseCache, cache_key
from app.evals.labels import Label, check_labels, load_label, save_label
from app.evals.scoring import Counts, score_posting, score_run, summarize
from app.llm.base import LLMResponse, ProviderStats
from app.prompts import PROMPT_VERSION
from app.schemas import PostingExtraction
from app.skills import SKILL_ALIASES, find_skills, normalize_skill_name

POSTING = (
    "Requirements: Python, PostgreSQL and Docker. 2+ years. Bachelor's degree.\n"
    "Nice to have: Kubernetes.\n"
)


def make_label(posting_id="p1", **overrides) -> Label:
    data = {
        "id": posting_id,
        "company": "Example Co",
        "role": "Backend Engineer",
        "source_url": None,
        "split": "dev",
        "status": "done",
        "required_skills": ["Python", "PostgreSQL", "Docker"],
        "preferred_skills": ["Kubernetes"],
        "min_years_experience": 2,
        "degree": "bachelors",
        "clearance": "unspecified",
        "role_type": "backend",
        "notes": None,
    }
    data.update(overrides)
    return Label.model_validate(data)


def make_extraction(required, preferred, **overrides) -> PostingExtraction:
    data = {
        "required_skills": [{"name": n, "evidence": n} for n in required],
        "preferred_skills": [{"name": n, "evidence": n} for n in preferred],
        "min_years_experience": 2,
        "degree": "bachelors",
        "clearance": "unspecified",
        "role_type": "backend",
    }
    data.update(overrides)
    return PostingExtraction.model_validate(data)


def write_posting(evals_dir: Path, label: Label, text: str = POSTING) -> None:
    (evals_dir / "postings").mkdir(parents=True, exist_ok=True)
    (evals_dir / "postings" / f"{label.id}.txt").write_text(text)
    save_label(evals_dir, label)


def test_counts_metrics():
    counts = Counts(tp=3, fp=1, fn=2)
    assert counts.precision() == pytest.approx(0.75)
    assert counts.recall() == pytest.approx(0.6)
    assert counts.f1() == pytest.approx(2 * 0.75 * 0.6 / (0.75 + 0.6))
    assert Counts().precision() is None
    assert Counts(fn=2).f1() == 0.0


def test_score_posting_skill_strict_and_category():
    label = make_label()
    extraction = make_extraction(["Python", "Docker", "Kubernetes"], ["PostgreSQL", "Redis"])
    score = score_posting(label, extraction)

    assert (score.skill.tp, score.skill.fp, score.skill.fn) == (4, 1, 0)
    assert (score.strict.tp, score.strict.fp, score.strict.fn) == (2, 3, 2)
    assert (score.category_correct, score.category_total) == (2, 4)
    assert score.false_positives == ["Redis"]
    assert score.false_negatives == []
    assert {m["skill"] for m in score.category_mismatches} == {"Kubernetes", "PostgreSQL"}


def test_score_posting_fields():
    label = make_label()
    extraction = make_extraction([], [], degree="masters", min_years_experience=None)
    score = score_posting(label, extraction)
    assert score.fields == {
        "min_years_experience": False,
        "degree": False,
        "clearance": True,
        "role_type": True,
    }
    assert score.field_mismatches["degree"] == {"expected": "bachelors", "predicted": "masters"}


def test_score_normalizes_names_on_both_sides():
    label = make_label(required_skills=["postgres", "k8s"], preferred_skills=[])
    extraction = make_extraction(["PostgreSQL", "Kubernetes"], [])
    score = score_posting(label, extraction)
    assert (score.strict.tp, score.strict.fp, score.strict.fn) == (2, 0, 0)


def test_failed_extraction_counts_as_all_misses():
    score = score_posting(make_label(), None)
    assert (score.skill.tp, score.skill.fp, score.skill.fn) == (0, 0, 4)
    assert not any(score.fields.values())


def test_score_run_micro_average_and_per_skill():
    labels = [make_label(f"p{i}") for i in range(3)]
    pairs = [
        (labels[0], make_extraction(["Python", "PostgreSQL", "Docker"], ["Kubernetes"])),
        (labels[1], make_extraction(["Python", "Docker"], ["Kubernetes"])),
        (labels[2], make_extraction(["Python", "Docker", "Java"], [])),
    ]
    result = score_run(pairs)
    assert result.metrics["skill_precision"] == pytest.approx(9 / 10)
    assert result.metrics["skill_recall"] == pytest.approx(9 / 12)
    assert result.metrics["degree_accuracy"] == 1.0
    assert result.per_skill["PostgreSQL"]["recall"] == pytest.approx(1 / 3)
    assert result.per_skill["Python"]["precision"] == 1.0
    assert "Java" not in result.per_skill


def test_summarize():
    assert summarize([0.5, None, 0.7]) == {"mean": pytest.approx(0.6), "min": 0.5, "max": 0.7}
    assert summarize([None]) is None


def test_alias_map_canonical_names_map_to_themselves():
    for canonical in set(SKILL_ALIASES.values()):
        assert normalize_skill_name(canonical) == canonical


def test_find_skills_keyword_draft():
    text = "React Native and Node.js; C++ but not R&D. Go-based, ready to go. rest assured."
    assert find_skills(text) == ["React Native", "Node.js", "C++", "Go"]


def test_cache_hit_and_miss(tmp_path):
    cache = ResponseCache(tmp_path)
    key = cache_key("groq", "m", "v1", "text", 1)
    assert cache.get(key) is None
    cache.put(key, {"a": 1})
    assert cache.get(key) == {"a": 1}
    assert cache_key("groq", "m", "v1", "text", 2) != key
    assert cache_key("groq", "m", "v2", "text", 1) != key
    assert cache_key("ollama", "m", "v1", "text", 1) != key
    assert cache_key("groq", "m", "v1", "other text", 1) != key


def test_label_add_writes_keyword_draft(tmp_path):
    source = tmp_path / "in.txt"
    source.write_text(POSTING)
    evals_dir = tmp_path / "evals"
    argv = ["add", "acme-1", "--file", str(source), "--company", "Acme", "--role", "SWE"]
    assert label_cli.main(argv, evals_dir=evals_dir) == 0

    label = load_label(evals_dir / "labels" / "acme-1.json")
    assert label.status == "draft"
    assert label.split is None
    assert label.required_skills == []
    assert label.preferred_skills == ["Python", "PostgreSQL", "Docker", "Kubernetes"]
    assert (label.degree, label.clearance, label.role_type) == ("unspecified", "unspecified", None)
    assert (evals_dir / "postings" / "acme-1.txt").read_text() == POSTING
    assert label_cli.main(argv, evals_dir=evals_dir) == 1


def test_split_assigns_and_refuses_to_move_heldout(tmp_path):
    for i in range(5):
        write_posting(tmp_path, make_label(f"p{i}", split=None))
    write_posting(tmp_path, make_label("draft", split=None, status="draft"))

    assert label_cli.main(["split", "--heldout", "2", "--seed", "42"], evals_dir=tmp_path) == 0
    splits = {p.stem: load_label(p).split for p in (tmp_path / "labels").glob("*.json")}
    assert list(splits.values()).count("heldout") == 2
    assert list(splits.values()).count("dev") == 3
    assert splits["draft"] is None
    heldout = {k for k, v in splits.items() if v == "heldout"}

    before = {p.name: p.read_text() for p in (tmp_path / "labels").glob("*.json")}
    assert label_cli.main(["split", "--heldout", "1", "--seed", "42"], evals_dir=tmp_path) == 1
    assert label_cli.main(["split", "--heldout", "0", "--seed", "7"], evals_dir=tmp_path) == 1
    after = {p.name: p.read_text() for p in (tmp_path / "labels").glob("*.json")}
    assert after == before

    assert label_cli.main(["split", "--heldout", "2", "--seed", "7"], evals_dir=tmp_path) == 0
    splits = {p.stem: load_label(p).split for p in (tmp_path / "labels").glob("*.json")}
    assert {k for k, v in splits.items() if v == "heldout"} == heldout


def test_check_catches_bad_files(tmp_path):
    write_posting(tmp_path, make_label("good"))
    write_posting(tmp_path, make_label("alias", required_skills=["postgres"]))
    write_posting(tmp_path, make_label("dupe", preferred_skills=["Python"]))
    write_posting(tmp_path, make_label("norole", role_type=None))
    write_posting(tmp_path, make_label("unknown", preferred_skills=["Zig"]))
    bad = make_label("badenum").model_dump()
    bad["degree"] = "associate"
    (tmp_path / "labels" / "badenum.json").write_text(json.dumps(bad))
    (tmp_path / "labels" / "nopost.json").write_text(make_label("nopost").model_dump_json())
    (tmp_path / "labels" / "wrongid.json").write_text(make_label("other").model_dump_json())

    errors, warnings = check_labels(tmp_path)
    text = "\n".join(errors)
    assert "alias.json: 'postgres' in required_skills is not canonical; use 'PostgreSQL'" in text
    assert "dupe.json: 'Python' is listed twice" in text
    assert "norole.json: role_type must be set" in text
    assert "badenum.json: invalid label" in text
    assert "nopost.json: posting text" in text
    assert "wrongid.json: id 'other' does not match file name" in text
    assert not any(e.startswith("good.json") for e in errors)
    assert any("'Zig'" in w and "not in the alias map" in w for w in warnings)
    assert label_cli.main(["check"], evals_dir=tmp_path) == 1


class FakeProvider:
    name = "fake"
    model = "fake/model:1"

    def __init__(self):
        self.calls = 0
        self.stats = ProviderStats()

    def complete_json(self, system_prompt, user_prompt, json_schema):
        self.calls += 1
        body = {
            "required_skills": [
                {"name": "Python", "evidence": "Python"},
                {"name": "postgres", "evidence": "PostgreSQL"},
            ],
            "preferred_skills": [
                {"name": "k8s", "evidence": "Kubernetes"},
                {"name": "Rust", "evidence": "Rust experience"},
            ],
            "min_years_experience": 2,
            "degree": "bachelors",
            "clearance": "unspecified",
            "role_type": "backend",
        }
        return LLMResponse(json.dumps(body), self.name, self.model, 5, 50, 10)


def test_run_cli_with_fake_provider(tmp_path, capsys):
    evals_dir = tmp_path / "evals"
    cache_dir = tmp_path / "cache"
    write_posting(evals_dir, make_label("p1"))
    write_posting(evals_dir, make_label("p2", preferred_skills=[]), POSTING + "Remote.\n")
    write_posting(evals_dir, make_label("held", split="heldout"))
    write_posting(evals_dir, make_label("draft", status="draft"))

    provider = FakeProvider()
    argv = ["--provider", "groq", "--runs", "2"]
    kwargs = {"evals_dir": evals_dir, "cache_dir": cache_dir, "provider": provider}
    assert run_cli.main(argv, **kwargs) == 0
    assert provider.calls == 4

    results = sorted((evals_dir / "results").glob("*.json"))
    assert len(results) == 1
    assert results[0].name.endswith("_fake_fake-model-1_v2.json")
    result = json.loads(results[0].read_text())
    assert result["postings"] == ["p1", "p2"]
    assert result["cached_responses"] == 0
    assert result["metrics"]["skill_recall"]["mean"] == pytest.approx(5 / 7)
    assert result["metrics"]["skill_precision"]["mean"] == pytest.approx(5 / 6)
    assert result["top_false_positives"] == [["Kubernetes", 2]]
    row = next(r for r in result["per_posting"] if r["id"] == "p1" and r["run"] == 1)
    assert row["false_negatives"] == ["Docker"]
    assert row["category_mismatches"] == []
    assert [d["name"] for d in row["dropped_skills"]] == ["Rust"]

    out = capsys.readouterr().out
    assert "Top false negatives:" in out and "Docker" in out

    assert run_cli.main(argv, **kwargs) == 0
    assert provider.calls == 4
    summary = (evals_dir / "results" / "summary.md").read_text().splitlines()
    assert sum(line.startswith("| 20") for line in summary) == 2


def test_run_cli_heldout_warns(tmp_path, capsys):
    evals_dir = tmp_path / "evals"
    write_posting(evals_dir, make_label("held", split="heldout"))
    argv = ["--provider", "groq", "--split", "heldout", "--runs", "1"]
    kwargs = {"evals_dir": evals_dir, "cache_dir": tmp_path / "cache", "provider": FakeProvider()}
    assert run_cli.main(argv, **kwargs) == 0
    assert "held-out" in capsys.readouterr().err


def test_run_cli_no_done_labels(tmp_path):
    evals_dir = tmp_path / "evals"
    write_posting(evals_dir, make_label("draft", status="draft"))
    kwargs = {"evals_dir": evals_dir, "cache_dir": tmp_path / "cache", "provider": FakeProvider()}
    assert run_cli.main(["--provider", "groq"], **kwargs) == 1


class NoCallProvider:
    name = "fake"
    model = "fake/model:1"

    def __init__(self):
        self.stats = ProviderStats()

    def complete_json(self, system_prompt, user_prompt, json_schema):
        raise AssertionError("cached run must not call the provider")


def _seed_cache(cache_dir: Path, text: str, record: dict) -> None:
    key = cache_key("fake", "fake/model:1", PROMPT_VERSION, text, 1)
    ResponseCache(cache_dir).put(key, record)


def test_run_rescores_cached_raw_output_with_current_normalizer(tmp_path):
    evals_dir = tmp_path / "evals"
    cache_dir = tmp_path / "cache"
    text = POSTING + "We value CI/CD pipelines.\n"
    write_posting(
        evals_dir,
        make_label("p1", required_skills=["Python", "CI/CD"], preferred_skills=[]),
        text,
    )
    raw = make_extraction(["python", "CI/CD pipelines"], ["Rust"]).model_dump()
    _seed_cache(
        cache_dir,
        text,
        {
            "raw_text": json.dumps(raw),
            "raw_extraction": raw,
            "model": "fake/model:1",
            "latency_ms": 40,
            "wall_ms": 90,
            "input_tokens": 10,
            "output_tokens": 5,
            "retries": 0,
            "repaired": False,
        },
    )
    kwargs = {"evals_dir": evals_dir, "cache_dir": cache_dir, "provider": NoCallProvider()}
    assert run_cli.main(["--provider", "groq", "--runs", "1"], **kwargs) == 0

    result = json.loads(next((evals_dir / "results").glob("*.json")).read_text())
    assert result["cached_responses"] == 1
    assert result["metrics"]["skill_f1"]["mean"] == 1.0
    row = result["per_posting"][0]
    assert row["false_positives"] == []
    assert [d["name"] for d in row["dropped_skills"]] == ["Rust"]
    assert result["request_latency_ms"]["mean"] == 40
    assert result["wall_ms_per_posting"]["mean"] == 90


def test_run_rescores_old_format_cache_entries(tmp_path):
    evals_dir = tmp_path / "evals"
    cache_dir = tmp_path / "cache"
    write_posting(evals_dir, make_label("p1", required_skills=["Agile"], preferred_skills=[]))
    old = make_extraction(["Agile methodologies"], []).model_dump()
    _seed_cache(
        cache_dir,
        POSTING,
        {
            "extraction": old,
            "model": "fake/model:1",
            "latency_ms": 11000,
            "input_tokens": 10,
            "output_tokens": 5,
            "retries": 0,
            "dropped_skills": [],
            "kept_by_name": [],
        },
    )
    kwargs = {"evals_dir": evals_dir, "cache_dir": cache_dir, "provider": NoCallProvider()}
    assert run_cli.main(["--provider", "groq", "--runs", "1"], **kwargs) == 0

    result = json.loads(next((evals_dir / "results").glob("*.json")).read_text())
    assert result["metrics"]["skill_f1"]["mean"] == 1.0
    assert result["request_latency_ms"] == {"mean": None, "p50": None, "count": 0}
    assert result["wall_ms_per_posting"]["mean"] == 11000
