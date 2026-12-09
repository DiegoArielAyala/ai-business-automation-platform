from django.contrib import admin

from .models import StepRun, WorkflowRun


class StepRunInline(admin.TabularInline):
    model = StepRun
    extra = 0
    can_delete = False
    readonly_fields = (
        "step_index",
        "step_type",
        "step_name",
        "status",
        "input",
        "output",
        "error",
        "attempts",
        "next_attempt_at",
        "lease_id",
        "leased_until",
        "worker_id",
        "started_at",
        "finished_at",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(WorkflowRun)
class WorkflowRunAdmin(admin.ModelAdmin):
    list_display = ("id", "workflow", "status", "trigger", "created_at")
    list_filter = ("status", "trigger")
    readonly_fields = (
        "organization",
        "workflow",
        "workflow_version",
        "trigger",
        "status",
        "input",
        "output",
        "error",
        "started_at",
        "finished_at",
        "created_at",
        "updated_at",
    )
    inlines = [StepRunInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
