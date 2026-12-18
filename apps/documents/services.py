"""Document upload, chunking, search and deletion.

Uploads are validated before anything is written (type, size, encoding), the
text lives in PostgreSQL instead of the filesystem, and every read is scoped
to the organization. Search is PostgreSQL full-text with an ``icontains``
fallback — no embeddings, no provider call, no token cost (ADR 0013).
"""

import os

from django.conf import settings
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db import transaction
from django.db.models import Q

from apps.accounts.plans import get_limit

from .chunking import split_text
from .models import Document, DocumentChunk

# Only plain text: no parser dependencies, no archive/PDF attack surface.
ALLOWED_EXTENSIONS = {
    ".txt": Document.FileType.TXT,
    ".md": Document.FileType.MD,
    ".csv": Document.FileType.CSV,
    ".json": Document.FileType.JSON,
}
MAX_QUERY_CHARS = 500
MAX_QUERY_TERMS = 10


class DocumentError(Exception):
    """Document business rule violation, safe to show as a form message."""


def _safe_name(filename: str) -> str:
    """Keep only the basename: the client never chooses a path."""
    name = os.path.basename(str(filename or "").replace("\\", "/")).strip()
    return name[:255] or "document.txt"


def _file_type(filename: str) -> Document.FileType:
    _, extension = os.path.splitext(_safe_name(filename).lower())
    file_type = ALLOWED_EXTENSIONS.get(extension)
    if file_type is None:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise DocumentError(f"Unsupported file type. Allowed extensions: {allowed}.")
    return file_type


@transaction.atomic
def upload_document(*, organization, user, filename, data: bytes) -> Document:
    """Validate and store an uploaded text document for ``organization``."""
    if not isinstance(data, (bytes, bytearray)):
        raise DocumentError("Document content must be bytes.")
    if len(data) > int(settings.DOC_MAX_FILE_BYTES):
        raise DocumentError(f"File is too large (limit {int(settings.DOC_MAX_FILE_BYTES)} bytes).")
    file_type = _file_type(filename)
    if b"\x00" in data:
        raise DocumentError("That file is binary, not text.")
    try:
        text = bytes(data).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentError("File must be UTF-8 encoded text.") from exc

    limit = get_limit("DOC_ORG_MAX_COUNT", organization)
    if limit > 0 and Document.objects.for_organization(organization).count() >= limit:
        raise DocumentError(f"Document limit reached ({limit} per organization).")

    text = text.strip()
    if not text:
        raise DocumentError("Document is empty.")

    chunks = split_text(
        text,
        max_chars=int(settings.DOC_CHUNK_MAX_CHARS),
        max_chunks=int(settings.DOC_MAX_CHUNKS),
    )
    if not chunks:
        raise DocumentError("Document is empty.")

    document = Document.objects.create(
        organization=organization,
        name=_safe_name(filename),
        file_type=file_type,
        size_bytes=len(data),
        content=text,
        chunk_count=len(chunks),
        created_by=user,
    )
    DocumentChunk.objects.bulk_create(
        [
            DocumentChunk(
                organization=organization,
                document=document,
                chunk_index=index,
                content=chunk,
            )
            for index, chunk in enumerate(chunks)
        ]
    )
    return document


def delete_document(*, organization, document_id):
    """Delete a document of the active organization; ``None`` when foreign."""
    document = Document.objects.for_organization(organization).filter(pk=document_id).first()
    if document is None:
        return None
    document.delete()  # chunks cascade
    return document


def list_documents(*, organization):
    return Document.objects.for_organization(organization).order_by("-created_at")


def search_chunks(*, organization, query, top_k, match_any=False) -> list[dict]:
    """Return the best matching chunks of ``organization``, newest docs first.

    Ranking is PostgreSQL full-text (``simple`` config, so it does not depend
    on the data language) with an ``icontains`` fallback that also catches
    partial words. ``match_any`` turns that fallback into an OR over the
    query's terms — used when the query is built from the whole run payload,
    where AND semantics would match nothing. The query is always bound
    through the ORM.
    """
    query = str(query or "").strip()[:MAX_QUERY_CHARS]
    if not query:
        return []

    top_k = max(1, min(int(top_k or 1), 10))
    search_query = SearchQuery(query, config="simple", search_type="websearch")
    vector = SearchVector("content", config="simple")

    terms = query.split()[:MAX_QUERY_TERMS] if match_any else [query]
    text_match = Q()
    for term in terms:
        text_match |= Q(content__icontains=term)

    matches = (
        DocumentChunk.objects.for_organization(organization)
        .annotate(rank=SearchRank(vector, search_query), search=vector)
        .filter(Q(search=search_query) | text_match)
        .order_by("-rank", "-created_at", "document_id", "chunk_index")[: top_k * 3]
    )

    budget = int(get_limit("RETRIEVE_MAX_CHARS", organization))
    results = []
    used = 0
    for chunk in matches.select_related("document"):
        text = chunk.content
        if used >= budget:
            break
        if used + len(text) > budget:
            text = text[: max(budget - used, 0)]
        used += len(text)
        results.append(
            {
                "document": chunk.document.name,
                "chunk": chunk.chunk_index,
                "text": text,
            }
        )
        if len(results) >= top_k:
            break
    return results
