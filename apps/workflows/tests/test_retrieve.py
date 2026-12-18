"""The ``retrieve`` step: additive schema, worker execution, no AI cost."""

import pytest
from pydantic import ValidationError

from apps.accounts.tests.factories import OrganizationFactory
from apps.ai.providers import FakeAIProvider
from apps.documents.tests.factories import DocumentFactory
from apps.executions.models import AIUsageRecord, StepRun, WorkflowRun
from apps.executions.services import claim_step, execute_step, start_run
from apps.workflows.schema import validate_workflow_definition
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory

pytestmark = pytest.mark.django_db

RETRIEVE_DEFINITION = {
    "schema_version": 1,
    "steps": [
        {
            "type": "retrieve",
            "name": "Search documents",
            "query_template": "$email",
            "top_k": 3,
        },
        {
            "type": "ai",
            "name": "Classify lead",
            "prompt": "Classify the lead.",
        },
    ],
}


def make_run(definition, input_data=None, *, organization=None):
    organization = organization or OrganizationFactory()
    workflow = WorkflowFactory(organization=organization)
    create_workflow_version(
        organization=organization,
        workflow_id=workflow.id,
        definition=definition,
    )
    return start_run(
        organization=organization,
        workflow_id=workflow.id,
        input_data=input_data or {"email": "lead@example.com"},
    )


def execute_next(*, provider=None, client=None):
    """Claim the next eligible step (as the worker does) and execute it."""
    step = claim_step()
    assert step is not None, "no eligible step to claim"
    execute_step(step, provider=provider, client=client)
    step.refresh_from_db()
    return step


def add_chunk(organization, content, name="faq.md"):
    document = DocumentFactory(organization=organization, name=name)
    from apps.documents.models import DocumentChunk

    return DocumentChunk.objects.create(
        organization=organization,
        document=document,
        chunk_index=0,
        content=content,
    )


# --- Schema -----------------------------------------------------------------


def test_the_retrieve_step_validates():
    data = {
        "schema_version": 1,
        "steps": [{"type": "retrieve", "name": "Search", "query_template": "$email"}],
    }

    assert validate_workflow_definition(data)


def test_the_retrieve_step_is_optional_and_bounded():
    definition = validate_workflow_definition(
        {"schema_version": 1, "steps": [{"type": "retrieve", "name": "Search"}]}
    ).model_dump()

    assert definition["steps"][0]["query_template"] == ""
    assert definition["steps"][0]["top_k"] == 3

    with pytest.raises(ValidationError):
        validate_workflow_definition(
            {
                "schema_version": 1,
                "steps": [{"type": "retrieve", "name": "Search", "top_k": 50}],
            }
        )


def test_the_schema_version_stays_at_one():
    """A new step type is additive: published definitions keep validating."""
    definition = validate_workflow_definition(RETRIEVE_DEFINITION).model_dump()

    assert definition["schema_version"] == 1
    assert definition["steps"][0]["type"] == "retrieve"


def test_conditions_can_read_previous_step_output():
    data = {
        "schema_version": 1,
        "steps": [
            {"type": "retrieve", "name": "Search"},
            {
                "type": "ai",
                "name": "Classify",
                "prompt": "p",
                "when": [{"path": "steps.Search.count", "op": "gt", "value": 0}],
            },
        ],
    }

    assert validate_workflow_definition(data)


# --- Worker execution -------------------------------------------------------


def test_the_retrieve_step_stores_matches_in_the_output():
    organization = OrganizationFactory()
    add_chunk(organization, "A new lead@example.com asked about refunds.")
    make_run(RETRIEVE_DEFINITION, organization=organization)

    step = execute_next()

    assert step.status == StepRun.Status.SUCCEEDED
    assert step.output["query"] == "lead@example.com"
    assert step.output["count"] == 1
    assert "asked about refunds" in step.output["text"]
    assert step.output["chunks"][0]["document"] == "faq.md"


def test_retrieval_costs_no_tokens_and_writes_no_usage_record():
    organization = OrganizationFactory()
    add_chunk(organization, "Refunds are processed in 5 days.")
    make_run(RETRIEVE_DEFINITION, organization=organization)

    execute_next()

    assert not AIUsageRecord.objects.exists()


def test_an_empty_query_template_searches_the_whole_payload():
    definition = {
        "schema_version": 1,
        "steps": [{"type": "retrieve", "name": "Search"}],
    }
    organization = OrganizationFactory()
    add_chunk(organization, "Enterprise tier includes support.")
    make_run(definition, {"email": "a@b.c", "note": "enterprise"}, organization=organization)

    step = execute_next()

    assert step.output["count"] == 1


def test_the_ai_step_receives_previous_step_outputs():
    organization = OrganizationFactory()
    add_chunk(organization, "The lead@example.com asked about refunds.")
    make_run(RETRIEVE_DEFINITION, organization=organization)

    class CapturingProvider(FakeAIProvider):
        def run(self, request):
            self.captured = request
            return super().run(request)

    execute_next()
    provider = CapturingProvider()
    execute_next(provider=provider)

    steps_payload = provider.captured.input["steps"]
    assert steps_payload["Search documents"]["count"] == 1
    assert "asked about refunds" in steps_payload["Search documents"]["text"]
    # The same text counts towards AI_MAX_INPUT_CHARS because it is part of the input.
    assert steps_payload["Search documents"]["text"] in str(provider.captured.input)


def test_a_linear_ai_first_workflow_is_unchanged():
    """Without previous steps the AI payload has no ``steps`` key (no behaviour change)."""
    definition = {
        "schema_version": 1,
        "steps": [{"type": "ai", "name": "Classify", "prompt": "p"}],
    }

    class CapturingProvider(FakeAIProvider):
        def run(self, request):
            self.captured = request
            return super().run(request)

    make_run(definition, {"email": "a@b.c"})
    provider = CapturingProvider()

    execute_next(provider=provider)

    assert provider.captured.input == {"email": "a@b.c"}


def test_retrieval_is_scoped_to_the_run_organization():
    own = OrganizationFactory()
    foreign = OrganizationFactory()
    add_chunk(own, "own secret phrase")
    add_chunk(foreign, "own secret phrase")
    definition = {
        "schema_version": 1,
        "steps": [{"type": "retrieve", "name": "Search"}],
    }
    make_run(definition, {"q": "secret"}, organization=own)

    step = execute_next()

    assert step.output["count"] == 1


def test_a_condition_gates_the_ai_step_on_retrieval():
    definition = {
        "schema_version": 1,
        "steps": [
            {"type": "retrieve", "name": "Search"},
            {
                "type": "ai",
                "name": "Classify",
                "prompt": "p",
                "when": [{"path": "steps.Search.count", "op": "gt", "value": 0}],
            },
        ],
    }
    make_run(definition, {"q": "nothing matches this"})

    execute_next()
    ai_step = execute_next(provider=FakeAIProvider())

    assert ai_step.status == StepRun.Status.SKIPPED


def test_the_run_finishes_with_the_ai_output():
    organization = OrganizationFactory()
    add_chunk(organization, "Refunds are processed in 5 days.")
    run = make_run(RETRIEVE_DEFINITION, organization=organization)

    execute_next()
    execute_next(provider=FakeAIProvider())

    run.refresh_from_db()
    assert run.status == WorkflowRun.Status.SUCCEEDED
    assert run.output is not None
