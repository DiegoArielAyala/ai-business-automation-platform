"""Tests for the read-only visual canvas of a workflow definition (phase 6)."""

import re
import xml.etree.ElementTree as ET

import pytest
from django.urls import reverse

from apps.accounts.tests.factories import MembershipFactory, UserFactory
from apps.workflows.canvas import render_workflow_canvas
from apps.workflows.tests.factories import WorkflowFactory, WorkflowVersionFactory

pytestmark = pytest.mark.django_db


def _height(svg: str) -> int:
    """Extract the declared SVG height for layout assertions."""
    match = re.search(r'height="(\d+)"', svg)
    assert match, "SVG must declare a height"
    return int(match.group(1))


def definition(*steps):
    return {"schema_version": 1, "steps": list(steps)}


def ai_step(name="Classify lead", prompt="Classify the lead as hot, warm or cold.", **extra):
    step = {"type": "ai", "name": name, "prompt": prompt}
    step.update(extra)
    return step


def slack_step(name="Notify Slack", message="New lead: {{ category }}", **extra):
    step = {
        "type": "slack",
        "name": name,
        "webhook_url": "https://hooks.slack.com/services/T000/B000/XXXX",
        "message_template": message,
    }
    step.update(extra)
    return step


def http_step(name="Send HTTP request", url="https://api.example.com/leads", **extra):
    step = {"type": "http", "name": name, "url": url, "method": "POST"}
    step.update(extra)
    return step


# --- renderer -----------------------------------------------------------------


def test_renders_one_node_per_step():
    svg = render_workflow_canvas(definition(ai_step(), slack_step()))

    assert svg.count('data-step="') == 2
    assert "Classify lead" in svg
    assert "Notify Slack" in svg


def test_renders_step_type_labels_and_details():
    svg = render_workflow_canvas(
        definition(ai_step(), http_step(), slack_step()),
    )

    assert ">AI<" in svg
    assert ">HTTP<" in svg
    assert ">SLACK<" in svg
    # HTTP detail shows method and host, AI detail shows the prompt excerpt.
    assert "POST" in svg
    assert "api.example.com" in svg
    assert "Classify the lead as hot" in svg


def test_escapes_user_controlled_text():
    svg = render_workflow_canvas(
        definition(ai_step(name='<script>alert("x")</script>', prompt='"><img src=x onerror=1>')),
    )

    assert "<script>" not in svg
    assert "<img" not in svg
    assert "&lt;script&gt;" in svg


def test_renders_conditions_of_a_step():
    svg = render_workflow_canvas(
        definition(
            ai_step(),
            slack_step(
                when=[
                    {
                        "path": "steps.Classify lead.output.category",
                        "op": "eq",
                        "value": "warm",
                    }
                ]
            ),
        )
    )

    assert "steps.Classify lead.output.category" in svg
    assert "eq" in svg
    assert "warm" in svg


def test_renders_multiple_conditions_of_a_step():
    svg = render_workflow_canvas(
        definition(
            ai_step(
                when=[
                    {"path": "input.source", "op": "in", "value": ["web", "form"]},
                    {"path": "input.email", "op": "exists"},
                ]
            ),
        )
    )

    assert "input.source" in svg
    assert "input.email" in svg
    assert "exists" in svg


def test_truncates_long_detail_text():
    svg = render_workflow_canvas(definition(ai_step(prompt="x" * 8000)))

    assert "x" * 400 not in svg
    assert "…" in svg


def test_renders_up_to_the_step_limit():
    steps = [ai_step(name=f"Step {i}") for i in range(25)]
    svg = render_workflow_canvas(definition(*steps))

    assert svg.count('data-step="') == 25


def test_tolerates_a_malformed_stored_definition():
    # Stored JSONB is validated at publish time, but a bad row must not 500.
    svg = render_workflow_canvas({"steps": [{"type": "http"}]})

    assert svg.count('data-step="') == 1


def test_declares_viewbox_and_accessible_role():
    svg = render_workflow_canvas(definition(ai_step()))

    assert svg.startswith("<svg")
    assert 'role="img"' in svg
    assert "viewBox=" in svg


def test_output_is_a_single_svg_root():
    svg = render_workflow_canvas(definition(ai_step(), slack_step()))

    assert svg.count("<svg") == 1
    assert svg.rstrip().endswith("</svg>")


def test_output_is_well_formed_xml():
    # Escaping mistakes show up here: a stray "<" or "&" breaks the parse.
    svg = render_workflow_canvas(
        definition(
            ai_step(name='A < B & "C" > D', prompt="x & y < z > w"),
            slack_step(),
            http_step(),
        )
    )

    ET.fromstring(svg)


def test_canvas_grows_with_the_number_of_steps():
    small = render_workflow_canvas(definition(ai_step()))
    large = render_workflow_canvas(definition(*[ai_step(name=f"S{i}") for i in range(6)]))

    assert _height(large) > _height(small)


# --- view ---------------------------------------------------------------------


def test_canvas_requires_authentication(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization)
    WorkflowVersionFactory(workflow=workflow)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]))

    assert response.status_code == 302
    assert response.url.startswith("/accounts/login/")


def test_canvas_renders_for_a_member(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization, name="Lead triage")
    WorkflowVersionFactory(workflow=workflow)
    client.force_login(membership.user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]))

    content = response.content.decode()
    assert response.status_code == 200
    assert "Lead triage" in content
    assert "<svg" in content
    assert "Classify lead" in content


def test_canvas_redirects_when_the_user_has_no_membership(client):
    user = UserFactory()
    workflow = WorkflowFactory()
    WorkflowVersionFactory(workflow=workflow)
    client.force_login(user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]))

    assert response.status_code == 302
    assert response.url == reverse("core:dashboard")


def test_canvas_is_isolated_by_organization(client):
    foreign = MembershipFactory()
    workflow = WorkflowFactory(organization=foreign.organization)
    WorkflowVersionFactory(workflow=workflow)
    own = MembershipFactory()
    client.force_login(own.user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]))

    assert response.status_code == 404


def test_canvas_selects_the_requested_version(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization)
    WorkflowVersionFactory(
        workflow=workflow,
        version_number=1,
        definition=definition(ai_step(name="First version step")),
    )
    WorkflowVersionFactory(
        workflow=workflow,
        version_number=2,
        definition=definition(ai_step(name="Second version step")),
    )
    client.force_login(membership.user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]) + "?version=1")

    content = response.content.decode()
    assert response.status_code == 200
    assert "First version step" in content
    assert "Second version step" not in content


def test_canvas_renders_the_latest_version_by_default(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization)
    WorkflowVersionFactory(
        workflow=workflow,
        version_number=1,
        definition=definition(ai_step(name="First version step")),
    )
    WorkflowVersionFactory(
        workflow=workflow,
        version_number=2,
        definition=definition(ai_step(name="Second version step")),
    )
    client.force_login(membership.user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]))

    content = response.content.decode()
    assert response.status_code == 200
    assert "Second version step" in content
    assert "First version step" not in content


def test_canvas_rejects_an_unknown_version(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization)
    WorkflowVersionFactory(workflow=workflow, version_number=1)
    client.force_login(membership.user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]) + "?version=99")

    assert response.status_code == 404


def test_canvas_rejects_a_non_numeric_version(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization)
    WorkflowVersionFactory(workflow=workflow, version_number=1)
    client.force_login(membership.user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]) + "?version=abc")

    assert response.status_code == 404


def test_canvas_treats_an_empty_version_as_the_latest(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization)
    WorkflowVersionFactory(
        workflow=workflow,
        version_number=1,
        definition=definition(ai_step(name="First version step")),
    )
    WorkflowVersionFactory(
        workflow=workflow,
        version_number=2,
        definition=definition(ai_step(name="Second version step")),
    )
    client.force_login(membership.user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]) + "?version=")

    content = response.content.decode()
    assert response.status_code == 200
    assert "Second version step" in content


def test_canvas_renders_when_the_workflow_has_no_versions(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization, name="Empty workflow")
    client.force_login(membership.user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]))

    content = response.content.decode()
    assert response.status_code == 200
    assert "Empty workflow" in content
    assert "<svg" not in content


def test_canvas_escapes_a_hostile_step_name(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization)
    WorkflowVersionFactory(
        workflow=workflow,
        definition=definition(ai_step(name='<script>alert("x")</script>')),
    )
    client.force_login(membership.user)

    response = client.get(reverse("workflows:canvas", args=[workflow.id]))

    content = response.content.decode()
    assert response.status_code == 200
    assert "<script>alert(" not in content
    assert "&lt;script&gt;" in content


def test_detail_page_links_to_the_canvas(client):
    membership = MembershipFactory()
    workflow = WorkflowFactory(organization=membership.organization)
    WorkflowVersionFactory(workflow=workflow)
    client.force_login(membership.user)

    response = client.get(reverse("workflows:detail", args=[workflow.id]))

    assert response.status_code == 200
    assert reverse("workflows:canvas", args=[workflow.id]) in response.content.decode()


def test_renders_the_retrieve_step():
    retrieve = {
        "type": "retrieve",
        "name": "Search documents",
        "query_template": "$email",
        "top_k": 3,
    }

    svg = render_workflow_canvas(definition(ai_step(), retrieve))

    assert svg.count('data-step="') == 2
    assert ">RETRIEVE<" in svg
    assert "Search documents" in svg
    assert "$email" in svg


def test_renders_a_retrieve_step_without_a_query():
    retrieve = {"type": "retrieve", "name": "Search documents"}

    svg = render_workflow_canvas(definition(retrieve))

    assert ">RETRIEVE<" in svg
    assert "search all documents" in svg
