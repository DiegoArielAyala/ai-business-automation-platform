from django.contrib import admin

from .models import APIKey, APIRequest


@admin.register(APIKey)
class APIKeyAdmin(admin.ModelAdmin):
    # The hash and the plaintext never appear in the admin: only the public
    # prefix is enough for an operator to identify a credential.
    list_display = ("name", "prefix", "organization", "created_at", "last_used_at", "revoked_at")
    list_filter = ("revoked_at",)
    search_fields = ("name", "prefix")
    readonly_fields = ("prefix", "key_hash", "last_used_at", "revoked_at", "created_at")

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(APIRequest)
class APIRequestAdmin(admin.ModelAdmin):
    list_display = ("key", "created_at")
    readonly_fields = ("key", "created_at")
