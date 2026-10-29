import re
from dataclasses import dataclass

_LINE_RE = re.compile(r"[^\n]+")


@dataclass(frozen=True)
class Chunk:
    index: int
    text: str
    char_start: int
    char_end: int


def _split_long(text: str, start: int, end: int, size: int) -> list[tuple[int, int]]:
    pieces: list[tuple[int, int]] = []
    while end - start > size:
        cut = text.rfind(" ", start + 1, start + size + 1)
        if cut <= start:
            pieces.append((start, start + size))
            start += size
        else:
            pieces.append((start, cut))
            start = cut + 1
        while start < end and text[start] == " ":
            start += 1
    if start < end:
        pieces.append((start, end))
    return pieces


def _segments(text: str, size: int) -> list[tuple[int, int]]:
    segments: list[tuple[int, int]] = []
    for match in _LINE_RE.finditer(text):
        line = match.group()
        start = match.start() + (len(line) - len(line.lstrip()))
        end = match.start() + len(line.rstrip())
        if start < end:
            segments.extend(_split_long(text, start, end, size))
    return segments


def _overlap_tail(
    current: list[tuple[int, int]], next_end: int, size: int, overlap: int
) -> list[tuple[int, int]]:
    tail: list[tuple[int, int]] = []
    for segment in reversed(current):
        candidate = [segment, *tail]
        if current[-1][1] - segment[0] > overlap or next_end - segment[0] > size:
            break
        tail = candidate
    return tail


def chunk_text(text: str, size: int = 800, overlap: int = 100) -> list[Chunk]:
    if size <= 0:
        raise ValueError("chunk size must be positive")
    if not 0 <= overlap < size:
        raise ValueError("chunk overlap must be at least 0 and smaller than the chunk size")

    spans: list[tuple[int, int]] = []
    current: list[tuple[int, int]] = []
    for segment in _segments(text, size):
        if current and segment[1] - current[0][0] > size:
            spans.append((current[0][0], current[-1][1]))
            current = _overlap_tail(current, segment[1], size, overlap)
        current.append(segment)
    if current:
        spans.append((current[0][0], current[-1][1]))

    return [
        Chunk(index=i, text=text[start:end], char_start=start, char_end=end)
        for i, (start, end) in enumerate(spans)
    ]
