import uuid

from app.ask import AskResult, Citation
from app.evals.answers import format_comparison, summarize
from app.evals.retrieval import Question


def question(qid: str, qtype: str = "specific", relevant=("acme",)) -> Question:
    return Question(id=qid, question="?", relevant=list(relevant), type=qtype)


def answer(
    sentences: int,
    uncited: list[str],
    intros: list[str] = (),
    abstained: bool = False,
    cited_external: str | None = None,
) -> AskResult:
    citations = (
        [Citation(1, uuid.UUID(int=1), uuid.UUID(int=2), cited_external, None, None, "")]
        if cited_external
        else []
    )
    return AskResult(
        answer="x",
        citations=citations,
        invalid_citations=[],
        uncited_sentences=list(uncited),
        abstained=abstained,
        retrieved=[],
        list_intro_sentences=list(intros),
        sentence_count=sentences,
    )


def test_summarize_reports_coverage_with_and_without_list_intros():
    rows = [
        (
            question("a"),
            answer(4, ["Two match:", "Plain claim."], ["Two match:"], cited_external="acme"),
        ),
        (question("b"), answer(2, [], cited_external="other")),
        (question("c"), answer(0, [], abstained=True)),
        (question("u", "unanswerable", ()), answer(0, [], abstained=True)),
    ]

    summary = summarize(rows)

    assert summary["citation_coverage"] == 4 / 6
    assert summary["list_intros"] == 1
    assert summary["citation_coverage_excl_intros"] == 4 / 5
    assert summary["false_abstention_rate"] == 1 / 3
    assert summary["abstention_rate_unanswerable"] == 1.0
    assert summary["relevant_posting_cited_rate"] == 1 / 2


def test_format_comparison_has_one_row_per_run():
    summary = summarize([(question("a"), answer(1, [], cited_external="acme"))])

    table = format_comparison([("ask-v1", 5, summary), ("ask-v2", 10, summary)])

    lines = table.splitlines()
    assert lines[0].startswith("| prompt | k | coverage (all) | coverage (no intros)")
    assert lines[2].startswith("| ask-v1 | 5 | 100.0% | 100.0% | 0 |")
    assert lines[3].startswith("| ask-v2 | 10 |")
