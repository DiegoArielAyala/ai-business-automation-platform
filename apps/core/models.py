from django.db import models


class TimeStampedModel(models.Model):
    """Abstract base model with creation and update timestamps."""

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TenantQuerySet(models.QuerySet):
    def for_organization(self, organization):
        """Return only rows that belong to the given organization."""
        return self.filter(organization=organization)


class TenantModel(TimeStampedModel):
    """Base model for data owned by an organization."""

    organization = models.ForeignKey(
        "accounts.Organization",
        on_delete=models.CASCADE,
        related_name="%(app_label)s_%(class)ss",
    )

    objects = TenantQuerySet.as_manager()

    class Meta:
        abstract = True
