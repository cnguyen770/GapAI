from itertools import pairwise

import pytest

from app.chunking import chunk_text

LINES = [
    f"Line {i:02d}: experience with distributed systems and Python services." for i in range(40)
]
TEXT = "\n".join(LINES)


def test_chunks_respect_size():
    chunks = chunk_text(TEXT, size=300, overlap=80)
    assert len(chunks) > 1
    assert all(len(c.text) <= 300 for c in chunks)


def test_offsets_map_back_to_original_text():
    chunks = chunk_text(TEXT, size=300, overlap=80)
    for i, chunk in enumerate(chunks):
        assert chunk.index == i
        assert TEXT[chunk.char_start : chunk.char_end] == chunk.text


def test_consecutive_chunks_overlap():
    chunks = chunk_text(TEXT, size=300, overlap=80)
    for previous, current in pairwise(chunks):
        assert current.char_start < previous.char_end
        assert previous.char_end - current.char_start <= 80


def test_chunks_cover_every_line_without_cutting_lines():
    chunks = chunk_text(TEXT, size=300, overlap=80)
    for chunk in chunks:
        assert set(chunk.text.split("\n")) <= set(LINES)
    covered = {line for chunk in chunks for line in chunk.text.split("\n")}
    assert covered == set(LINES)


def test_no_overlap_when_disabled():
    chunks = chunk_text(TEXT, size=300, overlap=0)
    for previous, current in pairwise(chunks):
        assert current.char_start > previous.char_end


def test_single_long_line_is_split():
    line = " ".join(f"word{i}" for i in range(400))
    text = f"Intro\n{line}\nOutro"
    chunks = chunk_text(text, size=200, overlap=50)
    assert all(len(c.text) <= 200 for c in chunks)
    assert all(text[c.char_start : c.char_end] == c.text for c in chunks)
    joined = " ".join(c.text for c in chunks)
    for i in range(400):
        assert f"word{i}" in joined


def test_long_line_without_spaces_is_hard_split():
    text = "x" * 450
    chunks = chunk_text(text, size=200, overlap=50)
    assert [len(c.text) for c in chunks] == [200, 200, 50]


@pytest.mark.parametrize("text", ["", "   ", "\n\n \n"])
def test_empty_text_gives_no_chunks(text):
    assert chunk_text(text) == []


def test_short_text_is_one_chunk():
    chunks = chunk_text("  Backend Engineer\nPython, Postgres  ")
    assert len(chunks) == 1
    assert chunks[0].text == "Backend Engineer\nPython, Postgres"


@pytest.mark.parametrize(("size", "overlap"), [(0, 0), (100, 100), (100, -1)])
def test_invalid_settings_raise(size, overlap):
    with pytest.raises(ValueError):
        chunk_text(TEXT, size=size, overlap=overlap)
