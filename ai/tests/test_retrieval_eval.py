import uuid
from collections import Counter

import pytest

from app.evals.labels import SplitError
from app.evals.retrieval import (
    Question,
    assign_splits,
    collapse_to_postings,
    fulltext_coverage,
    hit_at,
    load_questions,
    pick_winner,
    recall_at,
    reciprocal_rank,
    save_questions,
    score_question,
    summarize,
)
from app.retrieval import SearchResult


def chunk(external_id: str | None, n: int) -> SearchResult:
    return SearchResult(
        chunk_id=uuid.UUID(int=n),
        posting_id=uuid.UUID(int=1000 + hash(external_id) % 1000),
        external_id=external_id,
        company=None,
        title=None,
        text="",
        char_start=0,
        char_end=0,
        score=0.0,
    )


def test_collapse_keeps_first_occurrence_order():
    results = [chunk("a", 1), chunk("b", 2), chunk("a", 3), chunk("c", 4), chunk("b", 5)]

    assert collapse_to_postings(results) == ["a", "b", "c"]


def test_metrics_on_hand_example():
    results = [chunk("x", 1), chunk("x", 2), chunk("b", 3), chunk("y", 4), chunk("a", 5)]
    relevant = ["a", "b", "c"]

    at3 = score_question(results, relevant, 3)
    at5 = score_question(results, relevant, 5)

    assert at3["postings"] == ["x", "b"]
    assert at3 == {"hit": 1.0, "recall": pytest.approx(1 / 3), "mrr": 0.5, "postings": ["x", "b"]}
    assert at5["postings"] == ["x", "b", "y", "a"]
    assert at5["recall"] == pytest.approx(2 / 3)
    assert at5["mrr"] == 0.5
    assert score_question(results, relevant, 2) == {
        "hit": 0.0,
        "recall": 0.0,
        "mrr": 0.0,
        "postings": ["x"],
    }


def test_metric_helpers():
    assert hit_at([], ["a"]) == 0.0
    assert recall_at(["a", "b"], ["a", "b"]) == 1.0
    assert reciprocal_rank(["z", "y", "a"], ["a"]) == pytest.approx(1 / 3)


def test_summarize_excludes_unanswerable_and_groups_by_type():
    rows = [
        {"type": "specific", "scores": {"3": {"hit": 1.0, "recall": 1.0, "mrr": 1.0}}},
        {"type": "specific", "scores": {"3": {"hit": 0.0, "recall": 0.0, "mrr": 0.0}}},
        {"type": "multi", "scores": {"3": {"hit": 1.0, "recall": 0.5, "mrr": 0.5}}},
        {"type": "unanswerable", "scores": {"3": {"hit": 0.0, "recall": 0.0, "mrr": 0.0}}},
    ]

    summary = summarize(rows, [3])

    assert summary["overall"]["n"] == 3
    assert summary["overall"]["3"]["hit"] == pytest.approx(2 / 3)
    assert summary["specific"]["3"]["mrr"] == 0.5
    assert summary["multi"]["3"]["recall"] == 0.5
    assert "unanswerable" not in summary


def make_questions(counts: dict[str, int]) -> list[Question]:
    questions = []
    for qtype, n in counts.items():
        for i in range(n):
            questions.append(
                Question(
                    id=f"{qtype[:3]}{i:02d}",
                    question="?",
                    relevant=[] if qtype == "unanswerable" else ["p"],
                    type=qtype,
                )
            )
    return questions


COUNTS = {"specific": 12, "keyword": 9, "semantic": 9, "multi": 6, "unanswerable": 3}


def apply(questions, changed):
    by_id = {q.id: q for q in changed}
    return [by_id.get(q.id, q) for q in questions]


def test_split_keeps_every_type_in_both_splits():
    questions = make_questions(COUNTS)

    split = apply(questions, assign_splits(questions, 12, seed=42))

    counts = Counter((q.type, q.split) for q in split)
    assert sum(q.split == "heldout" for q in split) == 12
    assert all(q.split in ("dev", "heldout") for q in split)
    for qtype in COUNTS:
        assert counts[(qtype, "heldout")] >= 1
        assert counts[(qtype, "dev")] >= 1
    assert counts[("specific", "heldout")] in (3, 4)


def test_split_is_deterministic():
    questions = make_questions(COUNTS)

    first = assign_splits(questions, 12, seed=42)
    second = assign_splits(questions, 12, seed=42)

    assert [q.split for q in first] == [q.split for q in second]


def test_split_does_not_reassign_existing_questions():
    questions = apply(make_questions(COUNTS), assign_splits(make_questions(COUNTS), 12, seed=42))
    new = make_questions({"keyword": 2})
    new = [q.model_copy(update={"id": f"new{i}"}) for i, q in enumerate(new)]

    changed = assign_splits(questions + new, 13, seed=7)

    assert {q.id for q in changed} == {"new0", "new1"}
    assert sum(q.split == "heldout" for q in changed) == 1


def test_split_refuses_to_shrink_heldout():
    questions = apply(make_questions(COUNTS), assign_splits(make_questions(COUNTS), 12, seed=42))

    with pytest.raises(SplitError, match="refusing to move"):
        assign_splits(questions, 10, seed=42)


def test_split_rerun_changes_nothing():
    questions = apply(make_questions(COUNTS), assign_splits(make_questions(COUNTS), 12, seed=42))

    assert assign_splits(questions, 12, seed=1) == []


def test_questions_round_trip(tmp_path):
    path = tmp_path / "questions.jsonl"
    questions = make_questions({"specific": 2, "unanswerable": 1})

    save_questions(questions, path)

    assert load_questions(path) == questions
    first_line = path.read_text().splitlines()[0]
    assert first_line.startswith('{"id": "spe00", "question": "?", "relevant": ["p"]')


def test_fulltext_coverage_share():
    rows = [{"fulltext_candidates": n} for n in (0, 3, 50, 0)]

    assert fulltext_coverage(rows) == {"questions": 4, "with_candidates": 2, "share": 0.5}
    assert fulltext_coverage([{"fulltext_candidates": None}]) is None


def overall(recall5: float, mrr5: float) -> dict:
    return {"overall": {"5": {"hit": 1.0, "recall": recall5, "mrr": mrr5}}}


def test_pick_winner_by_recall_then_mrr_then_first():
    results = {
        (400, "vector"): overall(0.90, 0.80),
        (400, "hybrid"): overall(0.95, 0.70),
        (800, "vector"): overall(0.95, 0.75),
        (800, "hybrid"): overall(0.95, 0.75),
    }

    assert pick_winner(results) == (800, "vector")
