"""Smoke test command: passes on a healthy stack, cleans up after itself."""

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import Membership, Organization, User
from apps.executions.models import WorkflowRun
from apps.workflows.models import Workflow

pytestmark = pytest.mark.django_db


def test_smoke_test_passes_and_cleans_up(capsys):
    call_command("smoke_test")

    out = capsys.readouterr().out
    assert "Smoke test PASSED." in out
    assert "cleaned up" in out
    # Everything synthetic is gone.
    assert not Organization.objects.filter(name="SMOKE-DELETE-ME").exists()
    assert not User.objects.filter(email="smoke-test@example.com").exists()
    assert not Workflow.objects.filter(name="smoke-lead-triage").exists()
    assert not WorkflowRun.objects.filter(workflow__name="smoke-lead-triage").exists()


def test_smoke_test_keep_flag_leaves_data_for_inspection():
    call_command("smoke_test", "--keep")

    assert Organization.objects.filter(name="SMOKE-DELETE-ME").exists()
    assert Workflow.objects.filter(name="smoke-lead-triage").exists()

    # Clean up manually so the test leaves no residue either.
    org = Organization.objects.get(name="SMOKE-DELETE-ME")
    WorkflowRun.objects.filter(organization=org).delete()
    Workflow.objects.filter(organization=org).delete()
    User.objects.filter(email="smoke-test@example.com").delete()
    org.delete()


def test_smoke_test_cleans_up_even_when_the_run_fails(monkeypatch, capsys):
    # Force the AI provider to fail so the run cannot succeed.
    from apps.executions import services

    def broken_provider():
        raise RuntimeError("provider down")

    monkeypatch.setattr(services, "get_ai_provider", broken_provider)

    with pytest.raises(CommandError) as excinfo:
        call_command("smoke_test")

    assert "FAILED" in str(excinfo.value)
    assert not Organization.objects.filter(name="SMOKE-DELETE-ME").exists()
    assert not User.objects.filter(email="smoke-test@example.com").exists()


def test_smoke_test_uses_a_dedicated_membership_and_workflow():
    call_command("smoke_test", "--keep")

    org = Organization.objects.get(name="SMOKE-DELETE-ME")
    assert Membership.objects.filter(organization=org, role=Membership.Role.OWNER).exists()
    workflow = Workflow.objects.get(organization=org, name="smoke-lead-triage")
    assert workflow.versions.count() == 1

    WorkflowRun.objects.filter(organization=org).delete()
    workflow.delete()
    User.objects.filter(email="smoke-test@example.com").delete()
    org.delete()
