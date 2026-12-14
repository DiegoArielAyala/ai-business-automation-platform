"""Post-deploy smoke test: exercise the real E2E flow with synthetic data.

Runs against the deployed environment (real database, real worker code, the
configured AI provider) using a throwaway organization that is always cleaned
up. Exits non-zero on failure so it can gate a deployment.

Safe by design:
- creates its own organization/user/workflow (no existing data touched);
- uses synthetic lead data only (no PII);
- cleans up in a ``finally`` block, including on failure;
- never enables deliveries to arbitrary hosts: the workflow uses the AI step
  only, so no outbound URL is involved.

Usage:
    python manage.py smoke_test
    python manage.py smoke_test --keep   # leave data for manual inspection
"""

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.accounts.models import Membership, Organization, User
from apps.executions.models import StepRun, WorkflowRun
from apps.executions.services import start_run
from apps.workflows.services import create_workflow_with_version

TERMINAL_STATUSES = {
    WorkflowRun.Status.SUCCEEDED,
    WorkflowRun.Status.PARTIAL,
    WorkflowRun.Status.FAILED,
}

SMOKE_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {
            "type": "ai",
            "name": "Classify lead",
            "prompt": "Classify the lead as hot, warm or cold.",
        }
    ],
}


class Command(BaseCommand):
    help = "Run a synthetic end-to-end smoke test against this environment."

    def add_arguments(self, parser):
        parser.add_argument(
            "--keep",
            action="store_true",
            help="Do not delete the synthetic data (for manual inspection).",
        )
        parser.add_argument(
            "--max-steps",
            type=int,
            default=20,
            help="Maximum worker ticks before giving up (default: 20).",
        )

    def handle(self, *args, **options):
        from apps.executions.management.commands.run_worker import Command as Worker

        organization = None
        user = None
        workflow = None
        ok = False
        try:
            with transaction.atomic():
                # Synthetic, clearly identifiable data.
                organization = Organization.objects.create(name="SMOKE-DELETE-ME")
                user = User.objects.create_user(
                    email="smoke-test@example.com", password="Sm0ke-Test-Pass!"
                )
                Membership.objects.create(
                    user=user, organization=organization, role=Membership.Role.OWNER
                )
                workflow = create_workflow_with_version(
                    organization=organization,
                    name="smoke-lead-triage",
                    description="Synthetic smoke test workflow.",
                    definition=SMOKE_DEFINITION,
                )
                run = start_run(
                    organization=organization,
                    workflow_id=workflow.id,
                    input_data={"email": "smoke-lead@example.com", "name": "Smoke"},
                )
                self.stdout.write(f"Run {run.pk} created; driving worker...")

            # Drive the real worker command until the run reaches a final state.
            worker = Worker()
            for _ in range(options["max_steps"]):
                run.refresh_from_db()
                if run.status in TERMINAL_STATUSES:
                    break
                worker.handle(*[], **{"once": True, "sleep": 0})
            else:
                run.refresh_from_db()
                if run.status not in TERMINAL_STATUSES:
                    raise CommandError(f"Smoke test FAILED: run {run.pk} stuck in {run.status}.")

            run.refresh_from_db()
            steps = list(run.steps.order_by("step_index"))
            self._assert(
                run.status == WorkflowRun.Status.SUCCEEDED,
                f"run status is {run.status}, expected succeeded",
            )
            self._assert(
                all(step.status == StepRun.Status.SUCCEEDED for step in steps),
                "not all steps succeeded: " + ", ".join(f"{s.step_name}={s.status}" for s in steps),
            )
            self._assert(bool(run.output), "AI step produced no structured output")
            ok = True
            self.stdout.write(self.style.SUCCESS("Smoke test PASSED."))
            self.stdout.write(f"  run={run.pk} steps={len(steps)} output_keys={sorted(run.output)}")
        finally:
            if not options["keep"]:
                self._cleanup(organization, user, workflow)
            else:
                self.stdout.write("Synthetic data kept (--keep).")

        if not ok:
            raise CommandError("Smoke test FAILED (see errors above).")

    def _assert(self, condition: bool, message: str) -> None:
        if not condition:
            raise CommandError(f"Smoke test FAILED: {message}.")

    def _cleanup(self, organization, user, workflow) -> None:
        # Runs/versions cascade from the organization; delete explicitly in
        # dependency order so PROTECT foreign keys never block cleanup.
        with transaction.atomic():
            if organization is not None:
                WorkflowRun.objects.filter(organization=organization).delete()
            if workflow is not None:
                workflow.delete()
            if user is not None:
                user.delete()
            if organization is not None:
                organization.delete()
        self.stdout.write("Synthetic data cleaned up.")
