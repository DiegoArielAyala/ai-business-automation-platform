"""Document pages: listing, upload, download and deletion (org-scoped)."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.models import Membership
from apps.accounts.tests.factories import MembershipFactory, UserFactory
from apps.documents.models import Document
from apps.documents.services import upload_document

pytestmark = pytest.mark.django_db


def _login(client, role=Membership.Role.MEMBER):
    membership = MembershipFactory(role=role)
    client.force_login(membership.user)
    return membership


def _upload(organization, filename="notes.txt", data=b"Hello world.", user=None):
    return upload_document(organization=organization, user=user, filename=filename, data=data)


def test_anonymous_users_are_redirected_to_login(client):
    response = client.get(reverse("documents:list"))

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_the_page_lists_only_this_organizations_documents(client):
    membership = _login(client)
    own = _upload(membership.organization, filename="own.txt", data=b"own content")
    foreign = _upload(
        MembershipFactory().organization, filename="foreign.txt", data=b"foreign content"
    )

    content = client.get(reverse("documents:list")).content.decode()

    assert own.name in content
    assert foreign.name not in content


def test_a_member_can_upload_a_document(client):
    membership = _login(client)
    upload = SimpleUploadedFile(
        "guide.md", b"# Guide\n\nUseful text.", content_type="text/markdown"
    )

    response = client.post(reverse("documents:list"), {"file": upload})

    assert response.status_code == 302
    document = Document.objects.get()
    assert document.organization == membership.organization
    assert document.created_by == membership.user
    assert document.chunk_count == 1


def test_an_unsupported_file_is_rejected_with_a_message(client):
    _login(client)
    upload = SimpleUploadedFile("image.jpg", b"\xff\xd8 not text", content_type="image/jpeg")

    response = client.post(reverse("documents:list"), {"file": upload})

    assert Document.objects.count() == 0
    messages = [m.message for m in response.wsgi_request._messages]
    assert messages and "Unsupported file type" in messages[0]


def test_a_missing_file_is_reported(client):
    _login(client)

    response = client.post(reverse("documents:list"), {})

    assert Document.objects.count() == 0
    messages = [m.message for m in response.wsgi_request._messages]
    assert messages and "Choose a file" in messages[0]


def test_an_oversized_file_is_rejected_before_reading(settings, client):
    settings.DOC_MAX_FILE_BYTES = 10
    _login(client)
    upload = SimpleUploadedFile("big.txt", b"x" * 5000, content_type="text/plain")

    response = client.post(reverse("documents:list"), {"file": upload})

    assert Document.objects.count() == 0
    messages = [m.message for m in response.wsgi_request._messages]
    assert messages and "too large" in messages[0]


def test_a_member_can_delete_their_document(client):
    membership = _login(client)
    document = _upload(membership.organization, user=membership.user)

    response = client.post(reverse("documents:delete", args=[document.pk]))

    assert response.status_code == 302
    assert not Document.objects.exists()


def test_deleting_a_foreign_document_is_404(client):
    _login(client)
    foreign = _upload(MembershipFactory().organization, filename="foreign.txt")

    response = client.post(reverse("documents:delete", args=[foreign.pk]))

    assert response.status_code == 404
    assert Document.objects.filter(pk=foreign.pk).exists()


def test_download_returns_the_stored_text(client):
    membership = _login(client)
    document = _upload(membership.organization, filename="notes.txt", data=b"stored text")

    response = client.get(reverse("documents:download", args=[document.pk]))

    assert response.status_code == 200
    assert response.content == b"stored text"
    assert response["Content-Disposition"] == 'attachment; filename="notes.txt"'


def test_download_of_a_foreign_document_is_404(client):
    _login(client)
    foreign = _upload(MembershipFactory().organization, filename="foreign.txt")

    response = client.get(reverse("documents:download", args=[foreign.pk]))

    assert response.status_code == 404


def test_a_download_name_is_header_safe(client):
    membership = _login(client)
    document = _upload(membership.organization, filename='we"ird\r\nname.txt', data=b"text")

    response = client.get(reverse("documents:download", args=[document.pk]))

    assert response.status_code == 200
    assert response["Content-Disposition"] == 'attachment; filename="we_ird__name.txt"'


def test_users_without_an_organization_are_redirected(client):
    user = UserFactory()
    client.force_login(user)

    response = client.get(reverse("documents:list"))

    assert response.status_code == 302
    assert response.url == reverse("core:dashboard")


def test_the_navigation_links_to_documents(client):
    _login(client)

    content = client.get(reverse("core:dashboard")).content.decode()

    assert reverse("documents:list") in content
