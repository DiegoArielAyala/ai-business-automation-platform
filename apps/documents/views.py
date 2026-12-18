"""Document upload, listing, download and deletion (session, org-scoped)."""

import re

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.plans import get_limit

from .models import Document
from .services import DocumentError, delete_document, list_documents, upload_document


def _require_organization(request):
    if request.organization is None:
        messages.error(request, "No active organization is available for this account.")
    return request.organization


def _safe_download_name(name: str) -> str:
    """Header-safe filename: only ASCII letters, digits, dot, dash and underscore."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", name or "document.txt")
    return cleaned[:255] or "document.txt"


@login_required
@require_http_methods(["GET", "POST"])
def document_list(request):
    """List this organization's documents and accept a new upload."""
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            messages.error(request, "Choose a file to upload.")
        elif upload.size > int(settings.DOC_MAX_FILE_BYTES):
            # Checked before reading the stream so a huge body never lands in memory.
            messages.error(
                request,
                f"File is too large (limit {int(settings.DOC_MAX_FILE_BYTES)} bytes).",
            )
        else:
            try:
                document = upload_document(
                    organization=organization,
                    user=request.user,
                    filename=upload.name,
                    data=upload.read(),
                )
            except DocumentError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(
                    request,
                    f"{document.name} uploaded ({document.chunk_count} chunk(s)).",
                )
        return redirect("documents:list")

    documents = list_documents(organization=organization)
    return render(
        request,
        "documents/list.html",
        {
            "documents": documents,
            "max_bytes": int(settings.DOC_MAX_FILE_BYTES),
            "limit": get_limit("DOC_ORG_MAX_COUNT", organization),
            "used": documents.count(),
        },
    )


@login_required
@require_POST
def document_delete(request, document_id):
    """Delete one document of the active organization (chunks cascade)."""
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    document = delete_document(organization=organization, document_id=document_id)
    if document is None:
        raise Http404("Document not found.")
    messages.success(request, f"{document.name} deleted.")
    return redirect("documents:list")


@login_required
@require_GET
def document_download(request, document_id):
    """Download the stored text of a document of the active organization."""
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    document = Document.objects.for_organization(organization).filter(pk=document_id).first()
    if document is None:
        raise Http404("Document not found.")

    response = HttpResponse(document.content, content_type="text/plain; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{_safe_download_name(document.name)}"'
    return response
