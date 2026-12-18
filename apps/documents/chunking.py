"""Text chunking: a pure function with no I/O.

Chunks are what full-text search ranks and what a ``retrieve`` step returns,
so their size directly bounds the retrieval cost: ``DOC_CHUNK_MAX_CHARS``
per chunk, ``DOC_MAX_CHUNKS`` per document.
"""

import re

PARAGRAPH_SEPARATOR = re.compile(r"\n{2,}")


def split_text(text: str, *, max_chars: int, max_chunks: int) -> list[str]:
    """Split ``text`` into ordered chunks of at most ``max_chars`` characters.

    Paragraphs are kept together when they fit. Long paragraphs (CSV files,
    minified JSON) are split on line boundaries first and only hard-cut when a
    single line is still too long. The result never exceeds ``max_chunks``.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized or max_chars <= 0 or max_chunks <= 0:
        return []

    units = []
    for paragraph in PARAGRAPH_SEPARATOR.split(normalized):
        if not paragraph.strip():
            continue
        if len(paragraph) <= max_chars:
            units.append(paragraph.strip())
            continue
        # Long paragraph: pack its lines, then hard-cut anything still longer.
        buffer = ""
        for line in paragraph.split("\n"):
            candidate = f"{buffer}\n{line}" if buffer else line
            if len(candidate) <= max_chars:
                buffer = candidate
                continue
            if buffer:
                units.append(buffer)
            while len(line) > max_chars:
                units.append(line[:max_chars])
                line = line[max_chars:]
            buffer = line
        if buffer:
            units.append(buffer)

    chunks = []
    current = ""
    for unit in units:
        candidate = f"{current}\n\n{unit}" if current else unit
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            chunks.append(current)
        current = unit
        if len(chunks) >= max_chunks:
            return chunks[:max_chunks]

    if current and len(chunks) < max_chunks:
        chunks.append(current)
    return chunks[:max_chunks]
