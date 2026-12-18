import pytest
from django.urls import reverse

from apps.accounts.tests.factories import MembershipFactory, OrganizationFactory, UserFactory
from apps.executions.models import WorkflowRun
from apps.workflows.models import Workflow, WorkflowVersion
from apps.workflows.services import create_workflow_version
from apps.workflows.tests.factories import WorkflowFactory, sample_definition

pytestmark = pytest.mark.django_db


def slack_payload(**overrides):
    payload = {
        "name": "Lead triage",
        "description": "Classify inbound leads.",
        "ai_prompt": "Classify the lead as hot, warm or cold.",
        "action_type": "slack",
        "slack_webhook_url": "https://hooks.slack.com/services/T000/B000/XXXX",
        "slack_message_template": "New lead: {{ category }}",
        "http_url": "",
        "http_method": "POST",
        "http_body_template": "",
    }
    payload.update(overrides)
    return payload


def test_workflow_list_requires_authentication(client):
    response = client.get(reverse("workflows:list"))

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_workflow_list_only_shows_the_active_organization(client):
    own = MembershipFactory()
    foreign = MembershipFactory()
    WorkflowFactory(organization=own.organization, name="Own workflow")
    WorkflowFactory(organization=foreign.organization, name="Foreign workflow")
    client.force_login(own.user)

    response = client.get(reverse("workflows:list"))

    content = response.content.decode()
    assert response.status_code == 200
    assert "Own workflow" in content
    assert "Foreign workflow" not in content


def test_workflow_list_redirects_when_the_user_has_no_membership(client):
    user = UserFactory()
    client.force_login(user)

    response = client.get(reverse("workflows:list"))

    assert response.status_code == 302
    assert response.url == reverse("core:dashboard")


def test_create_page_renders(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.get(reverse("workflows:create"))

    assert response.status_code == 200
    assert "New workflow" in response.content.decode()


def test_create_workflow_with_slack_action(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.post(reverse("workflows:create"), slack_payload())

    assert response.status_code == 302
    workflow = Workflow.objects.get(name="Lead triage")
    assert workflow.organization == membership.organization
    assert response.url == reverse("workflows:detail", args=[workflow.id])

    version = workflow.versions.get()
    assert version.version_number == 1
    assert [step["type"] for step in version.definition["steps"]] == ["ai", "slack"]
    assert version.definition["steps"][1]["webhook_url"].startswith("https://hooks.slack.com/")


def test_create_workflow_with_http_action(client):
    membership = MembershipFactory()
    client.force_login(membership.user)
    payload = slack_payload(
        name="HTTP workflow",
        action_type="http",
        http_url="https://example.com/leads",
        http_method="PUT",
        http_body_template='{"lead": true}',
    )

    response = client.post(reverse("workflows:create"), payload)

    assert response.status_code == 302
    workflow = Workflow.objects.get(name="HTTP workflow")
    step = workflow.versions.get().definition["steps"][1]
    assert step["type"] == "http"
    assert step["method"] == "PUT"
    assert step["url"] == "https://example.com/leads"


def test_create_workflow_ignores_a_client_supplied_organization_id(client):
    own = MembershipFactory()
    foreign_organization = OrganizationFactory()
    client.force_login(own.user)

    response = client.post(
        reverse("workflows:create"),
        slack_payload(
            organization_id=foreign_organization.id, organization=foreign_organization.id
        ),
    )

    assert response.status_code == 302
    workflow = Workflow.objects.get(name="Lead triage")
    assert workflow.organization == own.organization
    assert not Workflow.objects.for_organization(foreign_organization).exists()


def test_create_workflow_requires_a_slack_webhook(client):
    membership = MembershipFactory()
    client.force_login(membership.user)
    payload = slack_payload()
    payload.pop("slack_webhook_url")

    response = client.post(reverse("workflows:create"), payload)

    assert response.status_code == 200
    assert Workflow.objects.count() == 0
    assert WorkflowVersion.objects.count() == 0


def test_create_workflow_requires_an_ai_prompt(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.post(reverse("workflows:create"), slack_payload(ai_prompt=""))

    assert response.status_code == 200
    assert Workflow.objects.count() == 0


def test_create_page_shows_the_condition_fields(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.get(reverse("workflows:create"))

    content = response.content.decode()
    assert response.status_code == 200
    assert "action_condition_path" in content
    assert "action_condition_op" in content


def test_create_workflow_with_a_condition(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.post(
        reverse("workflows:create"),
        slack_payload(
            action_condition_path="steps.Classify lead.output.category",
            action_condition_op="eq",
            action_condition_value="hot",
        ),
    )

    assert response.status_code == 302
    workflow = Workflow.objects.get(name="Lead triage")
    step = workflow.versions.get().definition["steps"][1]
    assert step["when"] == [
        {
            "path": "steps.Classify lead.output.category",
            "op": "eq",
            "value": "hot",
        }
    ]


def test_create_workflow_parses_json_condition_values(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.post(
        reverse("workflows:create"),
        slack_payload(
            action_condition_path="input.category",
            action_condition_op="in",
            action_condition_value='["hot", "warm"]',
        ),
    )

    assert response.status_code == 302
    step = Workflow.objects.get(name="Lead triage").versions.get().definition["steps"][1]
    assert step["when"][0]["value"] == ["hot", "warm"]


def test_create_workflow_rejects_a_condition_referencing_a_later_step(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.post(
        reverse("workflows:create"),
        slack_payload(
            action_condition_path="steps.Notify Slack.output.category",
            action_condition_op="exists",
        ),
    )

    assert response.status_code == 200
    assert "previous step" in response.content.decode()
    assert Workflow.objects.count() == 0
    assert WorkflowVersion.objects.count() == 0


def test_create_workflow_condition_requires_path_and_operator(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    path_only = client.post(
        reverse("workflows:create"),
        slack_payload(action_condition_path="input.email"),
    )
    assert path_only.status_code == 200
    assert "operator" in path_only.content.decode()
    assert Workflow.objects.count() == 0

    operator_only = client.post(
        reverse("workflows:create"),
        slack_payload(action_condition_op="eq", action_condition_value="x"),
    )
    assert operator_only.status_code == 200
    assert "path" in operator_only.content.decode()
    assert Workflow.objects.count() == 0


def test_create_workflow_condition_requires_a_value_when_not_exists(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.post(
        reverse("workflows:create"),
        slack_payload(action_condition_path="input.email", action_condition_op="eq"),
    )

    assert response.status_code == 200
    assert "value" in response.content.decode()
    assert Workflow.objects.count() == 0


def test_create_workflow_without_condition_stores_no_when(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.post(reverse("workflows:create"), slack_payload())

    assert response.status_code == 302
    steps = Workflow.objects.get(name="Lead triage").versions.get().definition["steps"]
    assert all("when" not in step for step in steps)


def test_create_workflow_rejects_a_duplicate_name(client):
    membership = MembershipFactory()
    WorkflowFactory(organization=membership.organization, name="Lead triage")
    client.force_login(membership.user)

    response = client.post(reverse("workflows:create"), slack_payload())

    assert response.status_code == 200
    assert (
        Workflow.objects.filter(organization=membership.organization, name="Lead triage").count()
        == 1
    )
    assert WorkflowVersion.objects.count() == 0


def test_detail_is_scoped_to_the_active_organization(client):
    own = MembershipFactory()
    foreign = MembershipFactory()
    own_workflow = WorkflowFactory(organization=own.organization)
    foreign_workflow = WorkflowFactory(organization=foreign.organization)
    client.force_login(own.user)

    own_response = client.get(reverse("workflows:detail", args=[own_workflow.id]))
    foreign_response = client.get(reverse("workflows:detail", args=[foreign_workflow.id]))

    assert own_response.status_code == 200
    assert foreign_response.status_code == 404


def test_detail_shows_the_latest_version(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization)
    version = create_workflow_version(
        organization=membership.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    client.force_login(membership.user)

    response = client.get(reverse("workflows:detail", args=[workflow.id]))

    content = response.content.decode()
    assert response.status_code == 200
    assert "v1" in content
    assert version.checksum in content


def test_create_workflow_requires_authentication(client):
    response = client.post(reverse("workflows:create"), slack_payload())

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")
    assert Workflow.objects.count() == 0


def test_run_now_creates_manual_run(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization, is_active=True)
    create_workflow_version(
        organization=membership.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    client.force_login(membership.user)

    response = client.post(
        reverse("workflows:run", args=[workflow.id]),
        {"input_json": '{"email": "lead@example.com"}'},
    )

    assert response.status_code == 302
    run = WorkflowRun.objects.get(workflow=workflow)
    assert run.trigger == WorkflowRun.Trigger.MANUAL
    assert run.created_by == membership.user
    assert run.input == {"email": "lead@example.com"}
    assert response.url == reverse("executions:detail", args=[run.id])


def test_run_now_rejects_invalid_json(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization, is_active=True)
    create_workflow_version(
        organization=membership.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    client.force_login(membership.user)

    response = client.post(reverse("workflows:run", args=[workflow.id]), {"input_json": "{"})

    assert response.status_code == 200
    assert WorkflowRun.objects.count() == 0


def test_run_now_rejects_non_object_json(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization, is_active=True)
    create_workflow_version(
        organization=membership.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    client.force_login(membership.user)

    response = client.post(reverse("workflows:run", args=[workflow.id]), {"input_json": "[]"})

    assert response.status_code == 200
    assert WorkflowRun.objects.count() == 0


def test_run_now_rejects_oversized_input(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization, is_active=True)
    create_workflow_version(
        organization=membership.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    client.force_login(membership.user)

    response = client.post(
        reverse("workflows:run", args=[workflow.id]),
        {"input_json": '{"data": "%s"}' % ("x" * 12000)},
    )

    assert response.status_code == 200
    assert WorkflowRun.objects.count() == 0


def test_run_now_rejects_inactive_workflow(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization, is_active=False)
    create_workflow_version(
        organization=membership.organization,
        workflow_id=workflow.id,
        definition=sample_definition(),
    )
    client.force_login(membership.user)

    response = client.post(reverse("workflows:run", args=[workflow.id]), {"input_json": "{}"})

    assert response.status_code == 404
    assert WorkflowRun.objects.count() == 0


def test_run_now_is_scoped_to_active_organization(client):
    own = MembershipFactory()
    foreign = MembershipFactory()
    foreign_workflow = WorkflowFactory(organization=foreign.organization, is_active=True)
    create_workflow_version(
        organization=foreign.organization,
        workflow_id=foreign_workflow.id,
        definition=sample_definition(),
    )
    client.force_login(own.user)

    response = client.post(
        reverse("workflows:run", args=[foreign_workflow.id]), {"input_json": "{}"}
    )

    assert response.status_code == 404
    assert WorkflowRun.objects.count() == 0


def test_create_workflow_can_include_a_retrieve_step(client):
    membership = MembershipFactory()
    client.force_login(membership.user)
    payload = slack_payload(use_documents="on", retrieve_query="$email $message")

    response = client.post(reverse("workflows:create"), payload)

    assert response.status_code == 302
    steps = Workflow.objects.get(name="Lead triage").versions.get().definition["steps"]
    assert [step["type"] for step in steps] == ["retrieve", "ai", "slack"]
    assert steps[0]["name"] == "Search documents"
    assert steps[0]["query_template"] == "$email $message"
    assert steps[0]["top_k"] == 3


def test_create_workflow_without_documents_has_no_retrieve_step(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.post(reverse("workflows:create"), slack_payload())

    assert response.status_code == 302
    steps = Workflow.objects.get(name="Lead triage").versions.get().definition["steps"]
    assert [step["type"] for step in steps] == ["ai", "slack"]


def test_create_page_shows_the_document_option(client):
    membership = MembershipFactory()
    client.force_login(membership.user)

    response = client.get(reverse("workflows:create"))
    content = response.content.decode()

    assert response.status_code == 200
    assert "Search my documents first" in content
    assert "Document search query" in content
