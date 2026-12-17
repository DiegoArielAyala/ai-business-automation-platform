from django.core.exceptions import ValidationError
from django.db import models

from apps.core.models import TenantModel
from apps.workflows.models import Workflow, WorkflowVersion


class WorkflowRun(TenantModel):
    """One execution of a pinned workflow version."""

    class Trigger(models.TextChoices):
        MANUAL = "manual", "Manual"
        WEBHOOK = "webhook", "Webhook"
        SCHEDULE = "schedule", "Schedule"
        API = "api", "API"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        PARTIAL = "partial", "Partially completed"
        FAILED = "failed", "Failed"

    workflow = models.ForeignKey(Workflow, on_delete=models.PROTECT, related_name="runs")
    workflow_version = models.ForeignKey(
        WorkflowVersion,
        on_delete=models.PROTECT,
        related_name="runs",
    )
    trigger = models.CharField(
        max_length=20,
        choices=Trigger.choices,
        default=Trigger.MANUAL,
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    input = models.JSONField(default=dict, blank=True)
    output = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    created_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="workflow_runs",
    )
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # Manual retries from the UI. ``last_retried_at`` feeds the per-organization
    # retry rate limit; ``retries`` is the per-run cap.
    retries = models.PositiveIntegerField(default=0)
    last_retried_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Run {self.pk} ({self.status})"

    def save(self, *args, **kwargs):
        if self.workflow_id and self.workflow.organization_id != self.organization_id:
            raise ValidationError("The run and its workflow must belong to the same organization.")
        if self.workflow_id and self.workflow_version_id:
            if self.workflow_version.workflow_id != self.workflow_id:
                raise ValidationError("The run version must belong to the selected workflow.")
            if self.workflow_version.organization_id != self.organization_id:
                raise ValidationError(
                    "The run and its workflow version must belong to the same organization."
                )
        super().save(*args, **kwargs)


class StepRun(TenantModel):
    """State of one step inside a workflow run."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        SKIPPED = "skipped", "Skipped"

    run = models.ForeignKey(WorkflowRun, on_delete=models.CASCADE, related_name="steps")
    step_index = models.PositiveIntegerField()
    step_type = models.CharField(max_length=20)
    step_name = models.CharField(max_length=100)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    input = models.JSONField(default=dict, blank=True)
    output = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    lease_id = models.UUIDField(null=True, blank=True)
    leased_until = models.DateTimeField(null=True, blank=True)
    worker_id = models.CharField(max_length=100, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["step_index"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "step_index"],
                name="unique_step_index_per_run",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "next_attempt_at"], name="steprun_status_next_idx"),
            models.Index(fields=["status", "leased_until"], name="steprun_status_lease_idx"),
        ]

    def __str__(self):
        return f"{self.run_id}:{self.step_index} {self.step_name} ({self.status})"

    def save(self, *args, **kwargs):
        if self.run_id and self.run.organization_id != self.organization_id:
            raise ValidationError("The step run and its run must belong to the same organization.")
        super().save(*args, **kwargs)


class AIUsageRecord(TenantModel):
    """Tracks AI usage for quota enforcement and audit."""

    class Status(models.TextChoices):
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"
        BLOCKED = "blocked", "Blocked"

    run = models.ForeignKey(WorkflowRun, on_delete=models.CASCADE, related_name="ai_usage_records")
    step_run = models.ForeignKey(
        StepRun,
        on_delete=models.CASCADE,
        related_name="ai_usage_records",
        null=True,
        blank=True,
    )
    provider = models.CharField(max_length=50)
    model = models.CharField(max_length=100, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices)
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    total_tokens = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "created_at"], name="aiusage_org_created_idx"),
            models.Index(
                fields=["organization", "status", "created_at"], name="aiusage_org_status_idx"
            ),
        ]

    def __str__(self):
        return f"AI usage {self.pk} ({self.status})"
