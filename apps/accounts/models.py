from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from apps.core.models import TenantQuerySet, TimeStampedModel


class UserManager(BaseUserManager):
    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("An email address is required.")
        email = self.normalize_email(email)
        user = self.model(email=email, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")

        return self.create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin, TimeStampedModel):
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)
    date_joined = models.DateTimeField(default=timezone.now)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []

    class Meta:
        ordering = ["email"]

    def __str__(self):
        return self.email


class Organization(TimeStampedModel):
    class Plan(models.TextChoices):
        FREE = "free", "Free"
        PRO = "pro", "Pro"

    name = models.CharField(max_length=255)
    slug = models.SlugField(max_length=255, unique=True)
    # No payment provider in V1: the plan is assigned by an operator (admin) and
    # selects which limits apply. See apps.accounts.plans.
    plan = models.CharField(max_length=20, choices=Plan.choices, default=Plan.FREE)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._build_unique_slug()
        super().save(*args, **kwargs)

    def _build_unique_slug(self):
        base = slugify(self.name) or "organization"
        candidate = base
        counter = 2
        while Organization.objects.filter(slug=candidate).exclude(pk=self.pk).exists():
            candidate = f"{base}-{counter}"
            counter += 1
        return candidate


class Membership(TimeStampedModel):
    class Role(models.TextChoices):
        OWNER = "owner", "Owner"
        MEMBER = "member", "Member"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships"
    )
    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="memberships"
    )
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.MEMBER)
    is_active = models.BooleanField(default=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "organization"], name="unique_membership_per_org"
            ),
        ]
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.user_id}:{self.organization_id} ({self.role})"


class MembershipInvitation(TimeStampedModel):
    """A single-use, expiring link that adds a user to an organization.

    The token is generated server-side with ``secrets`` and is rendered exactly
    once, in the response that creates it (the same pattern used for API keys),
    because there is no email provider in V1. Revoking or accepting the
    invitation is always scoped to the organization that issued it.
    """

    organization = models.ForeignKey(
        Organization, on_delete=models.CASCADE, related_name="invitations"
    )
    email = models.EmailField()
    token = models.CharField(max_length=64, unique=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="sent_invitations",
    )
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    objects = TenantQuerySet.as_manager()

    class Meta:
        ordering = ["created_at"]
        indexes = [models.Index(fields=["token"], name="invitation_token_idx")]

    def __str__(self):
        return f"{self.email}:{self.organization_id}"

    @property
    def status(self) -> str:
        if self.accepted_at is not None:
            return "accepted"
        if self.revoked_at is not None:
            return "revoked"
        if self.expires_at <= timezone.now():
            return "expired"
        return "pending"

    @property
    def is_pending(self) -> bool:
        return self.status == "pending"


class AuthAttempt(TimeStampedModel):
    """One failed auth attempt, logged for rate limiting (login/signup abuse).

    Not tenant-owned: attempts are keyed by client IP and/or email before any
    organization context exists. Rows are pruned opportunistically by
    ``purge_auth_attempts`` and by the recording helpers.
    """

    class Kind(models.TextChoices):
        LOGIN = "login", "Login"
        SIGNUP = "signup", "Signup"
        API = "api", "API"

    kind = models.CharField(max_length=20, choices=Kind.choices)
    # "ip" or "ip|email" for login; "ip" for signup.
    key = models.CharField(max_length=320)

    class Meta:
        indexes = [
            models.Index(fields=["kind", "key", "created_at"], name="authattempt_kind_key_idx"),
        ]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.kind}:{self.key}"
