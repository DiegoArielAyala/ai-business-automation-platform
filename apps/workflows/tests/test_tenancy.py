import pytest

from apps.workflows.models import Workflow, WorkflowVersion
from apps.workflows.tests.factories import WorkflowFactory, WorkflowVersionFactory

pytestmark = pytest.mark.django_db


def test_workflow_queryset_filters_by_organization():
    own = WorkflowFactory()
    foreign = WorkflowFactory()

    assert list(Workflow.objects.for_organization(own.organization)) == [own]
    assert list(Workflow.objects.for_organization(foreign.organization)) == [foreign]
    assert foreign not in Workflow.objects.for_organization(own.organization)


def test_version_queryset_filters_by_organization():
    own = WorkflowVersionFactory()
    foreign = WorkflowVersionFactory()

    assert list(WorkflowVersion.objects.for_organization(own.organization)) == [own]
    assert foreign not in WorkflowVersion.objects.for_organization(own.organization)
