"""Delete workflow runs older than the organization's retention window.

Runs are the bulk of stored data (JSONB input/output, step rows, AI usage
records), so retention prevents unbounded growth. Deletion happens in small
batches to keep locks short and avoid a long-running transaction that would
block the worker. Child rows (steps, usage records) go away through the
foreign-key cascade.

Retention is resolved per organization through ``apps.accounts.plans``, so a
plan can keep its history longer than another one. ``RUN_RETENTION_DAYS=0``
still disables purging for the whole deployment.

Intended to run from cron (see docs/deploy.md).
"""

from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.accounts.models import Organization
from apps.accounts.plans import get_limit
from apps.executions.models import WorkflowRun


class Command(BaseCommand):
    help = "Delete workflow runs older than each organization's retention window (0 disables)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report how many runs would be deleted without deleting anything.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=500,
            help="Runs deleted per batch (default: 500).",
        )

    def handle(self, *args, **options):
        if int(settings.RUN_RETENTION_DAYS) <= 0:
            self.stdout.write("Retention disabled (RUN_RETENTION_DAYS=0); nothing to do.")
            return

        batch_size = max(1, int(options["batch_size"]))
        deleted_total = 0

        for organization in Organization.objects.order_by("pk"):
            retention_days = get_limit("RUN_RETENTION_DAYS", organization)
            if retention_days <= 0:
                continue

            cutoff = timezone.now() - timedelta(days=retention_days)
            queryset = WorkflowRun.objects.filter(
                organization=organization, created_at__lt=cutoff
            ).order_by("created_at")
            total = queryset.count()
            if total == 0:
                continue

            if options["dry_run"]:
                self.stdout.write(
                    f"Would delete {total} run(s) of {organization.slug} "
                    f"older than {retention_days} days."
                )
                continue

            deleted = 0
            while True:
                # Re-evaluate each pass: deleted rows disappear from the queryset.
                pks = list(queryset.values_list("pk", flat=True)[:batch_size])
                if not pks:
                    break
                # Steps and AI usage records cascade from WorkflowRun.
                WorkflowRun.objects.filter(pk__in=pks).delete()
                deleted += len(pks)

            deleted_total += deleted
            self.stdout.write(
                f"Deleted {deleted} run(s) of {organization.slug} older than {retention_days} days."
            )

        if not options["dry_run"] and deleted_total == 0:
            self.stdout.write("No runs past their retention window.")
