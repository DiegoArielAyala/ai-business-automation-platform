import json
import logging
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import timedelta
from threading import Event, Thread
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from apps.accounts.models import Organization
from apps.accounts.plans import get_limit
from apps.ai.providers import AIProviderError, AIRequest, get_ai_provider
from apps.documents.services import search_chunks
from apps.workflows.models import Workflow, WorkflowSchedule
from apps.workflows.schema import StepType, evaluate_conditions

from .delivery import build_context, deliver_step, get_http_client, render_template
from .models import AIUsageRecord, StepRun, WorkflowRun

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
MAX_MANUAL_INPUT_BYTES = 10 * 1024
# Stored/logged step errors are bounded: exception messages can be arbitrarily
# large (provider responses, HTML error pages) and must not bloat the DB or logs.
MAX_STEP_ERROR_CHARS = 2000
MANUAL_RUNS_PER_MINUTE = 10
WEBHOOK_RUNS_PER_MINUTE = 10
API_RUNS_PER_MINUTE = 10
# Manual retry of a failed run: hard cap per run (prevents a single run from
# consuming the whole organizational retry budget).
MAX_RUN_RETRIES = 3
# Fixed 32-bit key for the system-wide rate-limit advisory lock (Postgres only,
# ADR 0002). Must fit in a signed bigint-friendly int4 range for pg_advisory_xact_lock.
_SYSTEM_RATE_LOCK_KEY = 0x53595354  # "SYST"
_WORKER_ID: str | None = None


def get_worker_id() -> str:
    """Return a stable identity for this worker process."""
    global _WORKER_ID
    if _WORKER_ID is None:
        _WORKER_ID = settings.WORKER_ID or (
            f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
        )
    return _WORKER_ID


def get_run(*, organization, run_id):
    """Return a run only when it belongs to the active organization."""
    return (
        WorkflowRun.objects.for_organization(organization)
        .select_related("workflow", "workflow_version", "created_by")
        .prefetch_related("steps")
        .filter(pk=run_id)
        .first()
    )


def list_runs(*, organization, workflow_id=None, status=None):
    """List runs for the active organization, optionally filtered."""
    runs = WorkflowRun.objects.for_organization(organization).select_related(
        "workflow", "workflow_version"
    )
    if workflow_id is not None:
        runs = runs.filter(workflow_id=workflow_id)
    if status in WorkflowRun.Status.values:
        runs = runs.filter(status=status)
    return runs


def validate_manual_run_input(raw_input: str) -> dict:
    """Validate manual run JSON input.

    Accepts an empty string as ``{}``. Enforces a 10 KB max and object-only JSON.
    """
    raw = "" if raw_input is None else str(raw_input)
    if not raw.strip():
        return {}
    size = len(raw.encode("utf-8"))
    if size > MAX_MANUAL_INPUT_BYTES:
        raise ValidationError(f"Input must be at most {MAX_MANUAL_INPUT_BYTES} bytes.")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValidationError("Input must be valid JSON.") from exc

    if not isinstance(data, dict):
        raise ValidationError("Input must be a JSON object.")
    return data


def _enforce_system_rate_limit(*, now):
    """Hard cap across all organizations.

    Counting a global counter needs a lock that is not tied to a single row, so we
    take a Postgres advisory lock for the duration of the surrounding transaction.
    ``pg_advisory_xact_lock`` is released automatically on commit/rollback, so the
    count + insert stay atomic without a dedicated counter table.
    """
    limit = int(getattr(settings, "SYSTEM_RUNS_PER_MINUTE", 0))
    if limit <= 0:
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_SYSTEM_RATE_LOCK_KEY])
    window_start = now - timedelta(minutes=1)
    system_count = WorkflowRun.objects.filter(
        trigger__in=[
            WorkflowRun.Trigger.MANUAL,
            WorkflowRun.Trigger.WEBHOOK,
            WorkflowRun.Trigger.SCHEDULE,
            WorkflowRun.Trigger.API,
        ],
        created_at__gte=window_start,
    ).count()
    if system_count >= limit:
        raise ValidationError(
            f"Rate limit exceeded: maximum {limit} runs per minute for the whole system."
        )


@transaction.atomic
def start_run(
    *,
    organization,
    workflow_id,
    trigger=WorkflowRun.Trigger.MANUAL,
    input_data=None,
    created_by=None,
    enforce_active=True,
):
    """Create a run pinned to the workflow's latest version and its step rows.

    Returns ``None`` when the workflow does not belong to the active
    organization, so callers cannot start runs for foreign data.
    """
    # Lock ordering: organization first, then workflow. Every rate-limit check in
    # this function follows this order so concurrent requests serialize instead of
    # deadlocking, and the org-wide count cannot race.
    Organization.objects.select_for_update().filter(pk=organization.pk).first()
    workflow = (
        Workflow.objects.for_organization(organization)
        .select_for_update()
        .filter(pk=workflow_id)
        .first()
    )
    if workflow is None:
        return None
    if enforce_active and not workflow.is_active:
        raise ValidationError("Inactive workflows cannot be executed.")

    rate_limited_triggers = {
        WorkflowRun.Trigger.MANUAL,
        WorkflowRun.Trigger.WEBHOOK,
        WorkflowRun.Trigger.SCHEDULE,
        WorkflowRun.Trigger.API,
    }
    if trigger in rate_limited_triggers:
        window_start = timezone.now() - timedelta(minutes=1)

        # Per-workflow window applies to manual/webhook/api: a schedule is
        # already throttled by its interval (minimum 5 minutes).
        if trigger in {WorkflowRun.Trigger.MANUAL, WorkflowRun.Trigger.WEBHOOK}:
            setting_name = (
                "MANUAL_RUNS_PER_MINUTE"
                if trigger == WorkflowRun.Trigger.MANUAL
                else "WEBHOOK_RUNS_PER_MINUTE"
            )
            default_limit = (
                MANUAL_RUNS_PER_MINUTE
                if trigger == WorkflowRun.Trigger.MANUAL
                else WEBHOOK_RUNS_PER_MINUTE
            )
            workflow_limit = get_limit(setting_name, organization, default=default_limit)
            workflow_count = WorkflowRun.objects.filter(
                organization=organization,
                workflow=workflow,
                trigger=trigger,
                created_at__gte=window_start,
            ).count()
            if workflow_count >= workflow_limit:
                raise ValidationError(
                    f"Rate limit exceeded: maximum {workflow_limit} {trigger} runs per minute for this workflow."
                )

        elif trigger == WorkflowRun.Trigger.API:
            api_limit = get_limit("API_RUNS_PER_MINUTE", organization, default=API_RUNS_PER_MINUTE)
            # 0 disables the per-workflow API top; the organization and system
            # caps still apply, so disabling it never opens an unlimited path.
            if api_limit > 0:
                api_count = WorkflowRun.objects.filter(
                    organization=organization,
                    workflow=workflow,
                    trigger=trigger,
                    created_at__gte=window_start,
                ).count()
                if api_count >= api_limit:
                    raise ValidationError(
                        f"Rate limit exceeded: maximum {api_limit} api runs per minute for this workflow."
                    )

        # Org-wide top: manual, webhook, scheduled and API runs across every workflow.
        org_limit = get_limit("ORG_RUNS_PER_MINUTE", organization)
        org_count = WorkflowRun.objects.filter(
            organization=organization,
            trigger__in=list(rate_limited_triggers),
            created_at__gte=window_start,
        ).count()
        if org_count >= org_limit:
            raise ValidationError(
                f"Rate limit exceeded: maximum {org_limit} runs per minute for this organization."
            )

        _enforce_system_rate_limit(now=timezone.now())

    version = workflow.versions.first()
    if version is None:
        raise ValidationError("A workflow needs at least one version before it can run.")

    if input_data is None:
        input_data = {}
    if not isinstance(input_data, dict):
        raise ValidationError("Input must be a JSON object.")

    run = WorkflowRun(
        organization=organization,
        workflow=workflow,
        workflow_version=version,
        trigger=trigger,
        input=input_data,
        created_by=created_by,
    )
    run.full_clean()
    run.save()

    for index, step in enumerate(version.definition.get("steps", [])):
        StepRun.objects.create(
            organization=organization,
            run=run,
            step_index=index,
            step_type=step["type"],
            step_name=step["name"],
        )

    return run


@transaction.atomic
def retry_run(*, organization, run_id):
    """Requeue the failed steps of a failed run.

    Only ``FAILED`` steps are reset, so steps that already succeeded are never
    executed (and delivered) twice. The run returns to ``RUNNING`` and the
    worker picks the reset steps up on its next poll.

    Returns ``None`` when the run belongs to another organization; raises
    ``ValidationError`` when the retry is not allowed (wrong state, inactive
    workflow, per-run cap or organizational rate limit).

    Lock ordering follows ``start_run``: organization first, then the run.
    """
    now = timezone.now()
    Organization.objects.select_for_update().filter(pk=organization.pk).first()
    run = (
        WorkflowRun.objects.for_organization(organization)
        .select_for_update(of=("self",))
        .select_related("workflow")
        .filter(pk=run_id)
        .first()
    )
    if run is None:
        return None

    if run.status != WorkflowRun.Status.FAILED:
        raise ValidationError("Only failed runs can be retried.")
    if not run.workflow.is_active:
        raise ValidationError("Inactive workflows cannot be executed.")
    if run.retries >= MAX_RUN_RETRIES:
        raise ValidationError(
            f"Retry limit reached: a run can be retried at most {MAX_RUN_RETRIES} times."
        )

    limit = get_limit("RUN_RETRIES_PER_MINUTE", organization, default=5)
    if limit > 0:
        window_start = now - timedelta(minutes=1)
        recent_retries = WorkflowRun.objects.filter(
            organization=organization, last_retried_at__gte=window_start
        ).count()
        if recent_retries >= limit:
            raise ValidationError(
                f"Rate limit exceeded: maximum {limit} retries per minute for this organization."
            )

    requeued = StepRun.objects.filter(run=run, status=StepRun.Status.FAILED).update(
        status=StepRun.Status.PENDING,
        attempts=0,
        error="",
        next_attempt_at=None,
        finished_at=None,
        started_at=None,
        lease_id=None,
        leased_until=None,
        worker_id="",
        updated_at=now,
    )
    if requeued == 0:
        raise ValidationError("The run has no failed steps to retry.")

    run.status = WorkflowRun.Status.RUNNING
    run.error = ""
    run.finished_at = None
    run.retries += 1
    run.last_retried_at = now
    run.save(
        update_fields=[
            "status",
            "error",
            "finished_at",
            "retries",
            "last_retried_at",
            "updated_at",
        ]
    )

    logger.info("Run %s manually retried (%s step(s) requeued).", run.pk, requeued)
    return run


SCHEDULE_BACKOFF_SECONDS = 60
MAX_SCHEDULES_PER_TICK = 10


@transaction.atomic
def trigger_due_schedules(*, now=None, max_schedules=MAX_SCHEDULES_PER_TICK):
    """Create runs for schedules whose next execution time has passed.

    Returns the runs created during this tick. Locking follows the canonical
    order used everywhere else — organization → workflow → schedule — and the
    schedule row is taken with ``SKIP LOCKED`` and re-checked after the lock is
    acquired, so concurrent workers cannot create duplicate runs for the same
    schedule.
    """
    now = now or timezone.now()
    due_ids = list(
        WorkflowSchedule.objects.filter(enabled=True, next_run_at__lte=now)
        .order_by("next_run_at", "id")
        .values_list("id", flat=True)[:max_schedules]
    )

    created = []
    for schedule_id in due_ids:
        probe = (
            WorkflowSchedule.objects.select_related("workflow")
            .filter(pk=schedule_id, enabled=True, next_run_at__lte=now)
            .first()
        )
        if probe is None:
            continue

        Organization.objects.select_for_update().filter(pk=probe.organization_id).first()
        Workflow.objects.select_for_update().filter(pk=probe.workflow_id).first()
        schedule = (
            WorkflowSchedule.objects.select_for_update(skip_locked=True, of=("self",))
            .select_related("workflow")
            .filter(pk=schedule_id, enabled=True, next_run_at__lte=now)
            .first()
        )
        if schedule is None:
            continue  # another worker claimed it, or it was just changed

        if not schedule.workflow.is_active:
            schedule.enabled = False
            schedule.next_run_at = None
            schedule.save(update_fields=["enabled", "next_run_at", "updated_at"])
            logger.info("Disabled schedule %s: its workflow is inactive.", schedule.pk)
            continue

        try:
            run = start_run(
                organization=schedule.organization,
                workflow_id=schedule.workflow_id,
                trigger=WorkflowRun.Trigger.SCHEDULE,
                input_data={},
            )
        except ValidationError as exc:
            # Rate limited: back off instead of failing the worker loop. The
            # schedule stays enabled and is retried on a later tick.
            logger.warning("Schedule %s skipped: %s", schedule.pk, _bounded_error(exc))
            schedule.next_run_at = now + timedelta(seconds=SCHEDULE_BACKOFF_SECONDS)
            schedule.save(update_fields=["next_run_at", "updated_at"])
            continue

        if run is None:
            continue

        schedule.last_run_at = now
        schedule.next_run_at = now + timedelta(minutes=schedule.interval_minutes)
        schedule.save(update_fields=["last_run_at", "next_run_at", "updated_at"])
        created.append(run)

    return created


def _eligible_steps(now):
    """Pending steps whose previous steps are already terminal.

    A step can only run when every earlier step succeeded or was intentionally
    skipped. This keeps a linear workflow ordered even with several workers.
    """
    unfinished_previous = StepRun.objects.filter(
        run=OuterRef("run"),
        step_index__lt=OuterRef("step_index"),
    ).exclude(status__in=[StepRun.Status.SUCCEEDED, StepRun.Status.SKIPPED])

    return (
        StepRun.objects.filter(
            status=StepRun.Status.PENDING,
            run__status__in=[WorkflowRun.Status.PENDING, WorkflowRun.Status.RUNNING],
        )
        .filter(Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now))
        .annotate(has_unfinished_previous=Exists(unfinished_previous))
        .filter(has_unfinished_previous=False)
    )


@transaction.atomic
def claim_step(*, now=None, worker_id=None):
    """Reserve one eligible step for a worker and give it a lease.

    ``select_for_update(skip_locked=True)`` lets several workers poll the same
    table without blocking each other. The row lock is released when this short
    transaction commits; execution happens outside it.

    The lease is the crash-detection mechanism: if the worker dies, another
    worker can reclaim the step after ``WORKER_LEASE_SECONDS``. ``lease_id`` is
    a fencing token, so a stalled worker cannot overwrite a newer claim.
    """
    now = now or timezone.now()
    step = (
        _eligible_steps(now)
        .select_for_update(skip_locked=True, of=("self",))
        .order_by("created_at", "step_index", "id")
        .first()
    )
    if step is None:
        return None

    step.status = StepRun.Status.RUNNING
    step.attempts += 1
    step.started_at = now
    step.finished_at = None
    step.next_attempt_at = None
    step.error = ""
    step.lease_id = uuid4()
    step.leased_until = now + timedelta(seconds=settings.WORKER_LEASE_SECONDS)
    step.worker_id = worker_id or get_worker_id()
    step.save(
        update_fields=[
            "status",
            "attempts",
            "started_at",
            "finished_at",
            "next_attempt_at",
            "error",
            "lease_id",
            "leased_until",
            "worker_id",
            "updated_at",
        ]
    )

    run = step.run
    if run.status == WorkflowRun.Status.PENDING:
        run.status = WorkflowRun.Status.RUNNING
        run.started_at = run.started_at or now
        run.save(update_fields=["status", "started_at", "updated_at"])

    return step


def _owned_step(step):
    """The current row for a step, only while this worker still holds the lease."""
    return StepRun.objects.filter(
        pk=step.pk,
        status=StepRun.Status.RUNNING,
        lease_id=step.lease_id,
    )


def renew_step_lease(step, *, now=None, lease_seconds=None):
    """Extend this worker's lease while a long step is still running.

    The update is fenced by ``lease_id`` so a stale worker cannot revive a step
    that was already recovered and claimed by someone else.
    """
    now = now or timezone.now()
    lease_seconds = settings.WORKER_LEASE_SECONDS if lease_seconds is None else lease_seconds
    leased_until = now + timedelta(seconds=lease_seconds)
    updated = StepRun.objects.filter(
        pk=step.pk,
        status=StepRun.Status.RUNNING,
        lease_id=step.lease_id,
    ).update(leased_until=leased_until, updated_at=now)
    if updated:
        step.leased_until = leased_until
    return bool(updated)


def _start_lease_heartbeat(step):
    """Renew the lease periodically until the returned stop function is called."""
    interval = float(getattr(settings, "WORKER_HEARTBEAT_SECONDS", 0) or 0)
    lease_seconds = float(settings.WORKER_LEASE_SECONDS)
    # Never let a misconfigured heartbeat interval exceed a third of the lease;
    # otherwise the lease could expire before the first renewal.
    if interval > 0 and lease_seconds > 0:
        interval = min(interval, lease_seconds / 3)
    if interval <= 0:
        return lambda: None

    stop = Event()

    def beat():
        try:
            while not stop.wait(interval):
                try:
                    if not renew_step_lease(step):
                        logger.warning(
                            "Lease heartbeat stopped for step %s: lease was lost.", step.pk
                        )
                        break
                except Exception:  # noqa: BLE001 - heartbeat must not kill the step
                    logger.warning("Lease heartbeat failed for step %s.", step.pk, exc_info=True)
        finally:
            connection.close()

    thread = Thread(target=beat, name=f"step-lease-{step.pk}", daemon=True)
    thread.start()

    def stop_heartbeat():
        stop.set()
        thread.join(timeout=interval + 1)

    return stop_heartbeat


def _estimate_total_tokens(request: AIRequest) -> int:
    # Cheap deterministic estimate used for preflight quota checks.
    text = request.prompt + "\n" + json.dumps(request.input, sort_keys=True, ensure_ascii=False)
    return max(1, len(text) // 4) + int(request.max_output_tokens)


def _reserve_ai_usage(step, provider, request: AIRequest, now):
    total_estimate = _estimate_total_tokens(request)
    input_limit = int(settings.AI_MAX_INPUT_CHARS)
    text_len = len(request.prompt) + len(
        json.dumps(request.input, sort_keys=True, ensure_ascii=False)
    )
    if text_len > input_limit:
        AIUsageRecord.objects.create(
            organization=step.organization,
            run=step.run,
            step_run=step,
            provider=getattr(provider, "name", "unknown"),
            model=getattr(provider, "model", ""),
            status=AIUsageRecord.Status.BLOCKED,
            total_tokens=0,
            error="AI input exceeds configured size limit.",
        )
        raise AIProviderError("AI input exceeds configured size limit.")

    window_start = now - timedelta(days=1)

    org_ai_runs = (
        AIUsageRecord.objects.filter(
            organization=step.organization,
            created_at__gte=window_start,
            status=AIUsageRecord.Status.SUCCEEDED,
        )
        .values("run_id")
        .distinct()
        .count()
    )
    if org_ai_runs >= get_limit("AI_ORG_DAILY_RUN_LIMIT", step.organization):
        AIUsageRecord.objects.create(
            organization=step.organization,
            run=step.run,
            step_run=step,
            provider=getattr(provider, "name", "unknown"),
            model=getattr(provider, "model", ""),
            status=AIUsageRecord.Status.BLOCKED,
            total_tokens=0,
            error="Organization daily AI run quota exceeded.",
        )
        raise AIProviderError("Organization daily AI run quota exceeded.")

    org_usage = AIUsageRecord.objects.filter(
        organization=step.organization,
        created_at__gte=window_start,
        status__in=[AIUsageRecord.Status.SUCCEEDED, AIUsageRecord.Status.BLOCKED],
    )
    org_tokens = sum(org_usage.values_list("total_tokens", flat=True))
    global_tokens = sum(
        AIUsageRecord.objects.filter(
            created_at__gte=window_start,
            status__in=[AIUsageRecord.Status.SUCCEEDED, AIUsageRecord.Status.BLOCKED],
        ).values_list("total_tokens", flat=True)
    )

    if org_tokens + total_estimate > get_limit("AI_ORG_DAILY_TOKEN_LIMIT", step.organization):
        AIUsageRecord.objects.create(
            organization=step.organization,
            run=step.run,
            step_run=step,
            provider=getattr(provider, "name", "unknown"),
            model=getattr(provider, "model", ""),
            status=AIUsageRecord.Status.BLOCKED,
            total_tokens=0,
            error="Organization daily AI token quota exceeded.",
        )
        raise AIProviderError("Organization daily AI token quota exceeded.")

    if global_tokens + total_estimate > int(settings.AI_GLOBAL_DAILY_TOKEN_LIMIT):
        AIUsageRecord.objects.create(
            organization=step.organization,
            run=step.run,
            step_run=step,
            provider=getattr(provider, "name", "unknown"),
            model=getattr(provider, "model", ""),
            status=AIUsageRecord.Status.BLOCKED,
            total_tokens=0,
            error="Global daily AI token quota exceeded.",
        )
        raise AIProviderError("Global daily AI token quota exceeded.")

    running_ai = (
        StepRun.objects.filter(
            organization=step.organization,
            status=StepRun.Status.RUNNING,
            step_type=StepType.AI,
        )
        .exclude(pk=step.pk)
        .count()
    )
    if running_ai >= get_limit("AI_ORG_CONCURRENCY_LIMIT", step.organization):
        AIUsageRecord.objects.create(
            organization=step.organization,
            run=step.run,
            step_run=step,
            provider=getattr(provider, "name", "unknown"),
            model=getattr(provider, "model", ""),
            status=AIUsageRecord.Status.BLOCKED,
            total_tokens=0,
            error="Organization AI concurrency limit exceeded.",
        )
        raise AIProviderError("Organization AI concurrency limit exceeded.")

    return total_estimate


def _run_provider_with_timeout(provider, request: AIRequest):
    """Run one provider call bounded by ``request.timeout_seconds``.

    A hung provider must not block the worker forever. The call runs in a
    short-lived helper thread; on timeout we stop waiting and fail the step.
    The thread is abandoned (Python cannot kill it), so providers should also
    honor ``timeout_seconds`` in their own network call — this is the backstop.
    """
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ai-call")
    try:
        future = executor.submit(provider.run, request)
        return future.result(timeout=request.timeout_seconds)
    except FutureTimeoutError as exc:
        raise AIProviderError(
            f"AI call timed out after {request.timeout_seconds:g} seconds."
        ) from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _execute_retrieve_step(step, now=None):
    """Search this organization's documents and store the matches in the output.

    Retrieval never calls the AI provider, so it costs no tokens and writes no
    ``AIUsageRecord``. The output shape is stable: ``query``, ``count``,
    ``chunks`` (document, chunk index, text) and the joined ``text`` that a
    later AI step reads as ``steps.<name>.text``.
    """
    definition = step.run.workflow_version.definition
    step_definition = definition["steps"][step.step_index]
    template = str(step_definition.get("query_template") or "").strip()
    query = _retrieve_query(step, step_definition)
    results = search_chunks(
        organization=step.organization,
        query=query,
        top_k=step_definition.get("top_k") or 3,
        # Without a template the query is the whole payload: match any of its
        # terms instead of requiring all of them at once.
        match_any=not template,
    )
    step.output = {
        "query": query,
        "count": len(results),
        "chunks": results,
        "text": "\n\n".join(item["text"] for item in results),
    }


def _retrieve_query(step, step_definition) -> str:
    """Render the step's query template, or fall back to the whole input."""
    template = str(step_definition.get("query_template") or "").strip()
    if template:
        # Same ``$placeholder`` renderer as HTTP/Slack: a missing key raises
        # DeliveryError and the step retries with the existing backoff.
        return render_template(template, build_context(step.run)).strip()[:500]

    input_data = step.run.input if isinstance(step.run.input, dict) else {}
    scalars = [
        str(value) for value in input_data.values() if isinstance(value, (str, int, float, bool))
    ]
    return " ".join(scalars).strip()[:500]


def _previous_step_outputs(step) -> dict:
    """Outputs of the steps that already ran, keyed by step name.

    Empty when the AI step is first (the editor's default), so existing
    linear workflows keep the exact same payload they had.
    """
    definition_steps = step.run.workflow_version.definition.get("steps", [])
    if not definition_steps[: step.step_index]:
        return {}

    outputs = {}
    previous_runs = (
        StepRun.objects.filter(
            run=step.run,
            step_index__lt=step.step_index,
            status=StepRun.Status.SUCCEEDED,
        )
        .order_by("step_index")
        .values("step_name", "output")
    )
    for previous in previous_runs:
        if isinstance(previous["output"], dict):
            outputs[previous["step_name"]] = previous["output"]
    return outputs


def _execute_ai_step(step, provider, now=None):
    now = now or timezone.now()
    definition = step.run.workflow_version.definition
    step_definition = definition["steps"][step.step_index]
    # Previous step outputs (retrieved context) are part of the input payload,
    # which also means they count towards AI_MAX_INPUT_CHARS.
    input_payload = dict(step.run.input) if isinstance(step.run.input, dict) else {}
    previous_outputs = _previous_step_outputs(step)
    if previous_outputs:
        input_payload = {**input_payload, "steps": previous_outputs}
    request = AIRequest(
        prompt=step_definition["prompt"],
        input=input_payload,
        max_output_tokens=min(int(settings.AI_MAX_OUTPUT_TOKENS), 8000),
        timeout_seconds=min(max(float(settings.AI_TIMEOUT_SECONDS), 0.1), 300.0),
    )
    estimate = _reserve_ai_usage(step, provider, request, now)
    try:
        response = _run_provider_with_timeout(provider, request)
    except Exception as exc:
        AIUsageRecord.objects.create(
            organization=step.organization,
            run=step.run,
            step_run=step,
            provider=getattr(provider, "name", "unknown"),
            model=getattr(provider, "model", ""),
            status=AIUsageRecord.Status.FAILED,
            total_tokens=estimate,
            error=str(exc)[:500],
        )
        raise

    total_tokens = int(response.input_tokens or 0) + int(response.output_tokens or 0)
    if total_tokens <= 0:
        total_tokens = estimate

    serialized = json.dumps(response.model_dump(mode="json"), ensure_ascii=False)
    if len(serialized) > int(settings.AI_MAX_OUTPUT_CHARS):
        AIUsageRecord.objects.create(
            organization=step.organization,
            run=step.run,
            step_run=step,
            provider=response.provider,
            model=response.model,
            status=AIUsageRecord.Status.FAILED,
            total_tokens=total_tokens,
            error="AI output exceeds configured size limit.",
        )
        raise AIProviderError("AI output exceeds configured size limit.")

    AIUsageRecord.objects.create(
        organization=step.organization,
        run=step.run,
        step_run=step,
        provider=response.provider,
        model=response.model,
        status=AIUsageRecord.Status.SUCCEEDED,
        input_tokens=int(response.input_tokens or 0),
        output_tokens=int(response.output_tokens or 0),
        total_tokens=total_tokens,
        error="",
    )
    step.output = response.model_dump(mode="json")


def _complete_step(step, now):
    """Mark a step succeeded, but only if this worker still owns the lease."""
    fields = {
        "status": StepRun.Status.SUCCEEDED,
        "output": step.output,
        "error": "",
        "finished_at": now,
        "next_attempt_at": None,
        "lease_id": None,
        "leased_until": None,
        "worker_id": "",
        "updated_at": now,
    }
    with transaction.atomic():
        updated = _owned_step(step).update(**fields)
        if not updated:
            logger.warning("Discarding result for step %s: lease was lost.", step.pk)
            step.refresh_from_db()
            return False
        for field, value in fields.items():
            setattr(step, field, value)
        _finalize_run(step.run, now)
    return True


def _bounded_error(exc) -> str:
    """Exception text safe to store and log: truncated to a fixed size."""
    return str(exc)[:MAX_STEP_ERROR_CHARS]


def _retry_or_fail(step, exc, now):
    """Requeue or fail a step, but only if this worker still owns the lease."""
    terminal = step.attempts >= MAX_ATTEMPTS
    fields = {
        "status": StepRun.Status.FAILED if terminal else StepRun.Status.PENDING,
        "error": _bounded_error(exc),
        "finished_at": now if terminal else None,
        "next_attempt_at": None if terminal else now + timedelta(seconds=2**step.attempts),
        "lease_id": None,
        "leased_until": None,
        "worker_id": "",
        "updated_at": now,
    }
    with transaction.atomic():
        updated = _owned_step(step).update(**fields)
        if not updated:
            logger.warning("Discarding failure for step %s: lease was lost.", step.pk)
            step.refresh_from_db()
            return False
        for field, value in fields.items():
            setattr(step, field, value)
        _finalize_run(step.run, now)
    return True


def _finalize_run(run, now):
    if run.status == WorkflowRun.Status.FAILED:
        return

    steps = list(run.steps.all())

    if any(step.status == StepRun.Status.FAILED for step in steps):
        run.status = WorkflowRun.Status.FAILED
        run.error = "One or more steps failed."
        run.finished_at = now
    elif all(step.status in {StepRun.Status.SUCCEEDED, StepRun.Status.SKIPPED} for step in steps):
        run.status = (
            WorkflowRun.Status.PARTIAL
            if any(step.status == StepRun.Status.SKIPPED for step in steps)
            else WorkflowRun.Status.SUCCEEDED
        )
        run.error = ""
        run.finished_at = now
    else:
        run.status = WorkflowRun.Status.RUNNING
        run.finished_at = None

    ai_outputs = [
        step.output.get("output")
        for step in steps
        if step.step_type == StepType.AI
        and step.status == StepRun.Status.SUCCEEDED
        and step.output.get("output") is not None
    ]
    if ai_outputs:
        run.output = ai_outputs[-1]

    run.save(update_fields=["status", "output", "error", "finished_at", "updated_at"])


@transaction.atomic
def recover_expired_steps(*, now=None):
    """Return steps whose worker died to the queue, or fail their last attempt.

    Rows are locked with ``SKIP LOCKED`` so several workers can recover in
    parallel. Rows without a lease are included for steps claimed before leases
    existed. A step that already used its last attempt is marked ``FAILED``.
    """
    now = now or timezone.now()
    expired = list(
        StepRun.objects.select_for_update(skip_locked=True, of=("self",))
        .select_related("run")
        .filter(
            Q(leased_until__isnull=True) | Q(leased_until__lt=now),
            status=StepRun.Status.RUNNING,
        )
        .order_by("leased_until", "id")
    )

    for step in expired:
        terminal = step.attempts >= MAX_ATTEMPTS
        fields = {
            "status": StepRun.Status.FAILED if terminal else StepRun.Status.PENDING,
            "error": (
                "Worker lease expired after the last attempt."
                if terminal
                else "Worker lease expired; step returned to the queue."
            ),
            "finished_at": now if terminal else None,
            "next_attempt_at": None if terminal else now + timedelta(seconds=2**step.attempts),
            "lease_id": None,
            "leased_until": None,
            "worker_id": "",
            "updated_at": now,
        }
        updated = StepRun.objects.filter(
            pk=step.pk,
            status=StepRun.Status.RUNNING,
        ).update(**fields)
        if not updated:
            continue
        for field, value in fields.items():
            setattr(step, field, value)
        _finalize_run(step.run, now)

    if expired:
        logger.info("Recovered %s expired step lease(s).", len(expired))
    return expired


def _condition_context(step):
    """Build the evaluation context: run input plus previous step outputs.

    Only steps with a lower index are visible, mirroring the validation-time
    rule that a condition may only reference previous steps. Among those, only
    succeeded steps contribute output: a skipped step left no value, so a
    condition that depends on it evaluates against null.
    """
    run = step.run
    previous = [s for s in run.steps.all() if s.step_index < step.step_index]
    input_data = run.input if isinstance(run.input, dict) else {}
    step_outputs = {
        s.step_name: s.output
        for s in previous
        if s.status == StepRun.Status.SUCCEEDED and isinstance(s.output, dict)
    }
    return {"input": input_data, "steps": step_outputs}, [s.step_name for s in previous]


def _condition_holds(step, step_definition) -> bool:
    """True when the step should execute (no condition, or all conditions hold)."""
    conditions = step_definition.get("when")
    if not conditions:
        return True
    context, previous_names = _condition_context(step)
    return evaluate_conditions(conditions, context=context, step_names=previous_names)


def _skip_step(step, now):
    """Mark a step skipped by its condition, only while this worker owns the lease.

    Mirrors ``_complete_step``: the write is fenced by ``lease_id`` so a
    stalled worker cannot skip a step that another worker has reclaimed. The
    attempt counted by the claim is given back — a skip is not an execution.
    """
    fields = {
        "status": StepRun.Status.SKIPPED,
        "output": {"skipped": "condition not met"},
        "error": "",
        "attempts": max(step.attempts - 1, 0),
        "finished_at": now,
        "next_attempt_at": None,
        "lease_id": None,
        "leased_until": None,
        "worker_id": "",
        "updated_at": now,
    }
    with transaction.atomic():
        updated = _owned_step(step).update(**fields)
        if not updated:
            logger.warning("Discarding skip for step %s: lease was lost.", step.pk)
            step.refresh_from_db()
            return False
        for field, value in fields.items():
            setattr(step, field, value)
        _finalize_run(step.run, now)
    return True


def execute_step(step, *, provider=None, client=None, now=None):
    """Execute an already-claimed step and update the run state."""
    now = now or timezone.now()
    if step.lease_id is None:
        raise ValueError("Step must be claimed before it can be executed.")

    stop_heartbeat = _start_lease_heartbeat(step)
    try:
        step_definition = step.run.workflow_version.definition["steps"][step.step_index]
        if not _condition_holds(step, step_definition):
            # Condition evaluation happens before any dispatch: a skipped AI
            # step never reaches the provider, so it consumes no quota.
            _skip_step(step, now)
            return step
        if step.step_type == StepType.AI:
            _execute_ai_step(step, provider or get_ai_provider(), now=now)
        elif step.step_type == StepType.RETRIEVE:
            _execute_retrieve_step(step, now=now)
        else:
            deliver_step(step, client or get_http_client())
    except Exception as exc:  # noqa: BLE001 - worker boundary records any failure
        logger.warning("Step %s failed: %s", step.pk, _bounded_error(exc))
        _retry_or_fail(step, exc, now)
        return step
    finally:
        stop_heartbeat()

    _complete_step(step, now)
    return step


def process_one_step(*, provider=None, client=None, now=None):
    """Tick the scheduler, recover dead leases, then claim and execute one step.

    Returns ``None`` when there is no work.
    """
    trigger_due_schedules(now=now)
    recover_expired_steps(now=now)
    step = claim_step(now=now)
    if step is None:
        return None
    return execute_step(step, provider=provider, client=client, now=now)
