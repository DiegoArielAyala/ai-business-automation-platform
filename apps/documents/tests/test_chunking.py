"""Chunking: pure-function behaviour with no database."""

from apps.documents.chunking import split_text


def test_empty_text_produces_no_chunks():
    assert split_text("", max_chars=100, max_chunks=10) == []
    assert split_text("   \n\n  ", max_chars=100, max_chunks=10) == []


def test_paragraphs_are_kept_together_when_they_fit():
    text = "First paragraph.\n\nSecond paragraph."

    chunks = split_text(text, max_chars=1000, max_chunks=10)

    assert chunks == ["First paragraph.\n\nSecond paragraph."]


def test_long_text_is_split_on_paragraph_boundaries():
    text = "\n\n".join(f"Paragraph number {index}." for index in range(10))

    chunks = split_text(text, max_chars=60, max_chunks=10)

    assert len(chunks) > 1
    assert all(len(chunk) <= 60 for chunk in chunks)
    # Order and content are preserved.
    assert "".join(chunks).replace("\n\n", "") == text.replace("\n\n", "")


def test_a_single_long_block_is_hard_cut():
    chunks = split_text("x" * 250, max_chars=100, max_chunks=10)

    assert [len(chunk) for chunk in chunks] == [100, 100, 50]


def test_long_lines_are_split_on_line_boundaries_first():
    csv_text = "\n".join(f"row-{index},value-{index}" for index in range(30))

    chunks = split_text(csv_text, max_chars=100, max_chunks=50)

    assert all(len(chunk) <= 100 for chunk in chunks)
    assert all("\n" in chunk for chunk in chunks[:-1])
    assert "row-0" in chunks[0]


def test_chunk_count_is_capped():
    text = "\n\n".join(f"Paragraph {index}." for index in range(100))

    chunks = split_text(text, max_chars=20, max_chunks=3)

    assert len(chunks) == 3


def test_zero_limits_produce_no_chunks():
    assert split_text("hello", max_chars=0, max_chunks=5) == []
    assert split_text("hello", max_chars=10, max_chunks=0) == []


def test_line_endings_are_normalized():
    chunks = split_text("a\r\n\r\nb", max_chars=100, max_chunks=5)

    assert chunks == ["a\n\nb"]
