import re
import uuid
from dataclasses import asdict, dataclass, field

from app.llm import LLMProvider
from app.prompts import ABSTAIN_ANSWER, ASK_PROMPT_VERSION, ask_system_prompt, ask_user_prompt
from app.retrieval import Mode, Retriever, SearchFilters, SearchResult

SNIPPET_CHARS = 240

_CITATION = r"[\[\u3010]\d+(?:\s*[,;]\s*\d+)*[\]\u3011]"
_CITATION_RE = re.compile(r"[\[\u3010](\d+(?:\s*[,;]\s*\d+)*)[\]\u3011]")
_BOUNDARY_RE = re.compile(rf"[.!?]+(?P<cites>(?:\s*{_CITATION})*)(?=\s|$)")
_ABBREVIATION_RE = re.compile(r"(?:^|[\s(])(?:(?:[A-Za-z]\.)+|etc\.|vs\.|approx\.)$", re.IGNORECASE)
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_HEADING_RE = re.compile(r"^\s*#+\s*")


@dataclass
class Citation:
    n: int
    chunk_id: uuid.UUID
    posting_id: uuid.UUID
    external_id: str | None
    company: str | None
    title: str | None
    snippet: str


@dataclass
class ParsedAnswer:
    cited: list[int]
    invalid_citations: list[int]
    sentences: list[str]
    uncited_sentences: list[str]
    abstained: bool
    list_intros: list[str] = field(default_factory=list)


@dataclass
class AskResult:
    answer: str
    citations: list[Citation]
    invalid_citations: list[int]
    uncited_sentences: list[str]
    abstained: bool
    retrieved: list[SearchResult]
    list_intro_sentences: list[str] = field(default_factory=list)
    sentence_count: int = 0
    prompt_version: str = ASK_PROMPT_VERSION
    provider: str | None = None
    model: str | None = None
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "answer": self.answer,
            "citations": [
                {
                    **asdict(c),
                    "chunk_id": str(c.chunk_id),
                    "posting_id": str(c.posting_id),
                }
                for c in self.citations
            ],
            "invalid_citations": self.invalid_citations,
            "uncited_sentences": self.uncited_sentences,
            "list_intro_sentences": self.list_intro_sentences,
            "abstained": self.abstained,
            "retrieved": [r.to_dict() for r in self.retrieved],
            "prompt_version": self.prompt_version,
            "provider": self.provider,
            "model": self.model,
        }


def format_excerpts(results: list[SearchResult]) -> str:
    blocks = []
    for n, result in enumerate(results, start=1):
        company = result.company or "Unknown company"
        title = result.title or "Untitled posting"
        blocks.append(f"[{n}] {company} — {title}\n{result.text}")
    return "\n\n".join(blocks)


def snippet(text: str, limit: int = SNIPPET_CHARS) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def is_abstention(text: str) -> bool:
    normalized = text.replace("’", "'").strip().strip("*_\"' ").strip()
    return normalized == ABSTAIN_ANSWER or normalized == ABSTAIN_ANSWER.rstrip(".")


def citation_numbers(text: str) -> list[int]:
    return [int(n) for group in _CITATION_RE.findall(text) for n in re.split(r"[,;]", group)]


def _has_words(text: str) -> bool:
    return bool(re.search(r"[A-Za-z0-9]", _CITATION_RE.sub("", text)))


def _is_list_item(line: str) -> bool:
    return bool(_BULLET_RE.match(line))


def _sentences_with_intro_flags(text: str) -> list[tuple[str, bool]]:
    lines = text.splitlines()
    sentences: list[tuple[str, bool]] = []
    for index, raw_line in enumerate(lines):
        line = _HEADING_RE.sub("", _BULLET_RE.sub("", raw_line)).strip()
        if not line:
            continue
        next_line = next((ln for ln in lines[index + 1 :] if ln.strip()), "")
        introduces_list = _is_list_item(next_line)
        line_sentences: list[str] = []
        start = 0
        for match in _BOUNDARY_RE.finditer(line):
            if not match.group("cites") and _ABBREVIATION_RE.search(line[start : match.end()]):
                continue
            piece = line[start : match.end()].strip()
            start = match.end()
            if piece:
                line_sentences.append(piece)
        rest = line[start:].strip()
        if rest:
            line_sentences.append(rest)
        for position, sentence in enumerate(line_sentences):
            is_last = position == len(line_sentences) - 1
            bare = _CITATION_RE.sub("", sentence).rstrip(" *_")
            sentences.append((sentence, is_last and introduces_list and bare.endswith(":")))

    merged: list[tuple[str, bool]] = []
    for sentence, intro in sentences:
        if not _has_words(sentence):
            if merged and _CITATION_RE.search(sentence):
                merged[-1] = (f"{merged[-1][0]} {sentence}", merged[-1][1])
            continue
        merged.append((sentence, intro))
    return merged


def split_sentences(text: str) -> list[str]:
    return [sentence for sentence, _ in _sentences_with_intro_flags(text)]


def list_intro_sentences(text: str) -> list[str]:
    return [sentence for sentence, intro in _sentences_with_intro_flags(text) if intro]


def parse_answer(text: str, excerpt_count: int) -> ParsedAnswer:
    if is_abstention(text):
        return ParsedAnswer([], [], [], [], abstained=True)

    cited: list[int] = []
    invalid: list[int] = []
    for n in citation_numbers(text):
        bucket = cited if 1 <= n <= excerpt_count else invalid
        if n not in bucket:
            bucket.append(n)

    flagged = _sentences_with_intro_flags(text)
    sentences = [s for s, _ in flagged]
    uncited = [
        s for s in sentences if not any(1 <= n <= excerpt_count for n in citation_numbers(s))
    ]
    intros = [s for s, intro in flagged if intro]
    return ParsedAnswer(cited, invalid, sentences, uncited, abstained=False, list_intros=intros)


class Asker:
    def __init__(
        self,
        retriever: Retriever,
        llm: LLMProvider,
        prompt_version: str = ASK_PROMPT_VERSION,
    ):
        self.retriever = retriever
        self.llm = llm
        self.prompt_version = prompt_version
        self.system_prompt = ask_system_prompt(prompt_version)

    def ask(
        self,
        question: str,
        k: int = 5,
        mode: Mode = "vector",
        filters: SearchFilters | None = None,
    ) -> AskResult:
        retrieved = self.retriever.search(question, k=k, mode=mode, filters=filters)
        if not retrieved:
            return AskResult(
                answer=ABSTAIN_ANSWER,
                citations=[],
                invalid_citations=[],
                uncited_sentences=[],
                abstained=True,
                retrieved=[],
                prompt_version=self.prompt_version,
            )

        response = self.llm.chat(
            self.system_prompt, ask_user_prompt(question, format_excerpts(retrieved))
        )
        answer = response.text.strip()
        parsed = parse_answer(answer, len(retrieved))
        citations = [
            Citation(
                n=n,
                chunk_id=retrieved[n - 1].chunk_id,
                posting_id=retrieved[n - 1].posting_id,
                external_id=retrieved[n - 1].external_id,
                company=retrieved[n - 1].company,
                title=retrieved[n - 1].title,
                snippet=snippet(retrieved[n - 1].text),
            )
            for n in parsed.cited
        ]
        return AskResult(
            answer=answer,
            citations=citations,
            invalid_citations=parsed.invalid_citations,
            uncited_sentences=parsed.uncited_sentences,
            abstained=parsed.abstained,
            retrieved=retrieved,
            list_intro_sentences=parsed.list_intros,
            sentence_count=len(parsed.sentences),
            prompt_version=self.prompt_version,
            provider=response.provider,
            model=response.model,
        )
