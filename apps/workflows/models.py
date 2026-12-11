import hashlib
import json
import secrets

from django.core.exceptions import ValidationError
from django.db import models
from pydantic import ValidationError as PydanticValidationError

from apps.core.models import TenantModel

from .schema import format_validation_errors, validate_workflow_definition


class Workflow(TenantModel):
    """Identity of a workflow. The executable content lives in its versions."""

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    webhook_token = models.CharField(max_length=64, unique=True, editable=False, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "name"],
                name="unique_workflow_name_per_org",
            ),
        ]
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if not self.webhook_token:
            self.webhook_token = secrets.token_urlsafe(32)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class WorkflowVersion(TenantModel):
    """Immutable, validated snapshot of a workflow definition."""

    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="versions")
    version_number = models.PositiveIntegerField()
    schema_version = models.PositiveSmallIntegerField(editable=False)
    definition = models.JSONField()
    checksum = models.CharField(max_length=64, editable=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workflow", "version_number"],
                name="unique_workflow_version_number",
            ),
        ]
        ordering = ["-version_number"]

    def __str__(self):
        return f"{self.workflow.name} v{self.version_number}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Workflow versions are immutable once created.")

        if self.workflow.organization_id != self.organization_id:
            raise ValidationError(
                "A workflow version must belong to the same organization as its workflow."
            )

        try:
            validated = validate_workflow_definition(self.definition)
        except PydanticValidationError as exc:
            raise ValidationError({"definition": format_validation_errors(exc)}) from exc

        self.definition = validated.model_dump(mode="json")
        self.schema_version = validated.schema_version
        self.checksum = _definition_checksum(self.definition)
        super().save(*args, **kwargs)


def _definition_checksum(definition: dict) -> str:
    canonical = json.dumps(definition, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
