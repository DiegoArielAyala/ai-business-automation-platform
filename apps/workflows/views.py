from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render

from .forms import WorkflowCreateForm
from .models import Workflow
from .services import create_workflow_with_version, get_workflow


def _require_organization(request):
    if request.organization is None:
        messages.error(request, "No active organization is available for this account.")
    return request.organization


@login_required
def workflow_list(request):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    workflows = Workflow.objects.for_organization(organization).prefetch_related("versions")
    return render(
        request,
        "workflows/list.html",
        {"organization": organization, "workflows": workflows},
    )


@login_required
def workflow_create(request):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    if request.method == "POST":
        form = WorkflowCreateForm(request.POST)
        if form.is_valid():
            try:
                workflow = create_workflow_with_version(
                    organization=organization,
                    name=form.cleaned_data["name"],
                    description=form.cleaned_data["description"],
                    definition=form.cleaned_data["definition"],
                )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, "Workflow created.")
                return redirect("workflows:detail", workflow_id=workflow.id)
    else:
        form = WorkflowCreateForm()

    return render(
        request,
        "workflows/form.html",
        {"organization": organization, "form": form},
    )


@login_required
def workflow_detail(request, workflow_id):
    organization = _require_organization(request)
    if organization is None:
        return redirect("core:dashboard")

    workflow = get_workflow(organization=organization, workflow_id=workflow_id)
    if workflow is None:
        raise Http404("Workflow not found.")

    version = workflow.versions.first()
    return render(
        request,
        "workflows/detail.html",
        {"organization": organization, "workflow": workflow, "version": version},
    )
