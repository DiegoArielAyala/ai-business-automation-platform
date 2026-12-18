"""Full-text search over organization documents (no embeddings)."""

import pytest

from apps.documents.services import search_chunks
from apps.documents.tests.factories import DocumentChunkFactory, DocumentFactory

pytestmark = pytest.mark.django_db


def _chunk(**kwargs):
    return DocumentChunkFactory(**kwargs)


def test_a_matching_chunk_is_returned():
    document = DocumentFactory(name="pricing.md")
    _chunk(document=document, content="Enterprise plans include priority support.")

    results = search_chunks(organization=document.organization, query="enterprise", top_k=5)

    assert len(results) == 1
    assert results[0]["document"] == "pricing.md"
    assert "priority support" in results[0]["text"]


def test_search_is_case_insensitive():
    document = DocumentFactory()
    _chunk(document=document, content="The SLA response time is one hour.")

    results = search_chunks(organization=document.organization, query="sla", top_k=5)

    assert len(results) == 1


def test_partial_words_match_through_the_fallback():
    document = DocumentFactory()
    _chunk(document=document, content="A lead from the enterprise segment.")

    results = search_chunks(organization=document.organization, query="enterpr", top_k=5)

    assert len(results) == 1


def test_non_matching_documents_are_excluded():
    document = DocumentFactory()
    _chunk(document=document, content="Nothing relevant here about shipping.")

    results = search_chunks(organization=document.organization, query="quantum", top_k=5)

    assert results == []


def test_results_are_scoped_to_the_organization():
    own = DocumentFactory(name="own.txt")
    foreign = DocumentFactory(name="foreign.txt")
    _chunk(document=own, content="own secret phrase")
    _chunk(document=foreign, content="own secret phrase")

    results = search_chunks(organization=own.organization, query="secret", top_k=5)

    assert len(results) == 1
    assert results[0]["document"] == "own.txt"


def test_top_k_limits_the_number_of_results():
    document = DocumentFactory()
    for index in range(5):
        _chunk(document=document, content=f"refund policy variation {index}")

    results = search_chunks(organization=document.organization, query="refund", top_k=2)

    assert len(results) == 2


def test_the_character_budget_bounds_the_payload(settings):
    settings.RETRIEVE_MAX_CHARS = 50
    document = DocumentFactory()
    _chunk(document=document, content="x" * 40)
    _chunk(document=document, content="y" * 40)

    results = search_chunks(organization=document.organization, query="x", top_k=5)

    assert results  # at least the first chunk is returned
    assert sum(len(item["text"]) for item in results) <= 50


def test_an_empty_query_returns_nothing():
    document = DocumentFactory()
    _chunk(document=document, content="anything")

    assert search_chunks(organization=document.organization, query="", top_k=5) == []
    assert search_chunks(organization=document.organization, query="   ", top_k=5) == []


def test_the_query_is_bounded():
    document = DocumentFactory()
    _chunk(document=document, content="short")

    results = search_chunks(organization=document.organization, query="a" * 5000, top_k=5)

    assert results == []


def test_results_carry_the_document_name_and_index():
    document = DocumentFactory(name="faq.md")
    _chunk(document=document, chunk_index=3, content="billing questions here")

    results = search_chunks(organization=document.organization, query="billing", top_k=5)

    assert results[0]["document"] == "faq.md"
    assert results[0]["chunk"] == 3


def test_top_k_is_clamped_to_a_maximum():
    document = DocumentFactory()
    for index in range(12):
        _chunk(document=document, content=f"policy clause {index}")

    results = search_chunks(organization=document.organization, query="policy", top_k=999)

    assert len(results) <= 10
