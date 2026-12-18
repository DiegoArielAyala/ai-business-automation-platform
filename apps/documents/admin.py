from django.contrib import admin

from .models import Document, DocumentChunk


class DocumentChunkInline(admin.TabularInline):
    model = DocumentChunk
    extra = 0
    max_num = 10
    can_delete = False
    fields = ("chunk_index", "content")
    readonly_fields = fields


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "file_type", "size_bytes", "chunk_count", "created_at")
    list_filter = ("file_type",)
    search_fields = ("name", "content")
    inlines = [DocumentChunkInline]
