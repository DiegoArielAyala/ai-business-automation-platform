import factory

from apps.accounts.tests.factories import OrganizationFactory
from apps.workflows.models import Workflow, WorkflowVersion


def sample_definition():
    return {
        "schema_version": 1,
        "steps": [
            {
                "type": "ai",
                "name": "Classify lead",
                "prompt": "Classify the lead as hot, warm, or cold.",
            },
        ],
    }


class WorkflowFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Workflow

    organization = factory.SubFactory(OrganizationFactory)
    name = factory.Sequence(lambda n: f"Workflow {n}")
    description = ""


class WorkflowVersionFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = WorkflowVersion

    workflow = factory.SubFactory(WorkflowFactory)
    organization = factory.LazyAttribute(lambda obj: obj.workflow.organization)
    version_number = factory.Sequence(lambda n: n + 1)
    definition = factory.LazyFunction(sample_definition)
