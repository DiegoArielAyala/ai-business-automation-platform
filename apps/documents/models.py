from django.conf import settings
from django.db import models

from apps.core.models import TenantModel


class Document(TenantModel):
    """One uploaded text file, stored as text (no files on disk, ADR 0013)."""

    class FileType(models.TextChoices):
        TXT = "txt", "Plain text"
        MD = "md", "Markdown"
        CSV = "csv", "CSV"
        JSON = "json", "JSON"

    name = models.CharField(max_length=255)
    file_type = models.CharField(max_length=10, choices=FileType.choices)
    size_bytes = models.PositiveIntegerField()
    content = models.TextField()
    chunk_count = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="uploaded_documents",
    )

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["organization", "created_at"], name="doc_org_created_idx")]

    def __str__(self):
        return f"{self.name} ({self.file_type}, {self.size_bytes} B)"


class DocumentChunk(TenantModel):
    """A searchable slice of a document.

    The organization is denormalized (ADR 0003) so every search is a single
    tenant-scoped query and never has to join through the document.
    """

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="chunks")
    chunk_index = models.PositiveIntegerField()
    content = models.TextField()

    class Meta:
        ordering = ["document_id", "chunk_index"]
        constraints = [
            models.UniqueConstraint(
                fields=["document", "chunk_index"], name="unique_chunk_per_document"
            ),
        ]
        indexes = [models.Index(fields=["organization", "chunk_index"], name="chunk_org_idx")]

    def __str__(self):
        return f"{self.document_id}:{self.chunk_index}"
