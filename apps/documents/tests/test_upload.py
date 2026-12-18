"""Upload validation: type, size, encoding, quotas and safe names."""

import pytest

from apps.accounts.tests.factories import MembershipFactory, OrganizationFactory
from apps.documents.models import Document, DocumentChunk
from apps.documents.services import DocumentError, upload_document

pytestmark = pytest.mark.django_db


def _upload(organization, filename="notes.txt", data=b"Hello world.", user=None):
    return upload_document(organization=organization, user=user, filename=filename, data=data)


def test_upload_stores_the_document_and_its_chunks():
    organization = OrganizationFactory()
    data = b"First paragraph.\n\nSecond paragraph."

    document = _upload(organization, filename="guide.md", data=data)

    assert document.organization == organization
    assert document.file_type == Document.FileType.MD
    assert document.size_bytes == len(data)
    assert document.chunk_count == 1
    assert document.content == data.decode()
    chunk = DocumentChunk.objects.get()
    assert chunk.organization == organization
    assert chunk.content == document.content


def test_upload_records_the_creator():
    membership = MembershipFactory()
    data = b"content"

    document = _upload(membership.organization, user=membership.user, data=data)

    assert document.created_by == membership.user


def test_unsupported_extensions_are_rejected():
    organization = OrganizationFactory()

    for filename in ("malware.exe", "photo.jpg", "archive.zip", "no-extension"):
        with pytest.raises(DocumentError):
            _upload(organization, filename=filename, data=b"text")

    assert not Document.objects.exists()


def test_oversized_files_are_rejected(settings):
    settings.DOC_MAX_FILE_BYTES = 10
    organization = OrganizationFactory()

    with pytest.raises(DocumentError, match="too large"):
        _upload(organization, data=b"x" * 11)

    assert not Document.objects.exists()


def test_binary_files_are_rejected():
    organization = OrganizationFactory()

    with pytest.raises(DocumentError, match="binary"):
        _upload(organization, data=b"PK\x00\x03\x04")

    assert not Document.objects.exists()


def test_non_utf8_files_are_rejected():
    organization = OrganizationFactory()

    with pytest.raises(DocumentError, match="UTF-8"):
        _upload(organization, data=b"\xff\xfe\xfa hello")

    assert not Document.objects.exists()


def test_empty_documents_are_rejected():
    organization = OrganizationFactory()

    with pytest.raises(DocumentError, match="empty"):
        _upload(organization, data=b"   \n\n  ")

    assert not Document.objects.exists()


def test_the_client_path_is_never_used_as_the_storage_name():
    organization = OrganizationFactory()

    document = _upload(organization, filename="../../etc/passwd.txt", data=b"content")

    assert document.name == "passwd.txt"


def test_document_quota_is_enforced(settings):
    settings.DOC_ORG_MAX_COUNT = 2
    organization = OrganizationFactory()

    _upload(organization, filename="one.txt", data=b"one")
    _upload(organization, filename="two.txt", data=b"two")

    with pytest.raises(DocumentError, match="limit reached"):
        _upload(organization, filename="three.txt", data=b"three")

    assert Document.objects.filter(organization=organization).count() == 2


def test_the_quota_is_per_organization(settings):
    settings.DOC_ORG_MAX_COUNT = 1
    first = OrganizationFactory()
    second = OrganizationFactory()

    _upload(first, filename="one.txt", data=b"one")
    _upload(second, filename="two.txt", data=b"two")

    assert Document.objects.count() == 2


def test_a_plan_can_raise_the_quota(settings):
    settings.DOC_ORG_MAX_COUNT = 1
    organization = OrganizationFactory(plan="pro")

    _upload(organization, filename="one.txt", data=b"one")
    _upload(organization, filename="two.txt", data=b"two")

    assert Document.objects.filter(organization=organization).count() == 2


def test_chunking_happens_on_upload():
    organization = OrganizationFactory()
    body = "\n\n".join(f"Paragraph {index} with enough words to be long." for index in range(60))

    document = _upload(organization, data=body.encode())

    assert document.chunk_count > 1
    assert document.chunks.count() == document.chunk_count
    assert list(document.chunks.values_list("chunk_index", flat=True)) == list(
        range(document.chunk_count)
    )
