"""Phase 2 — development runs: start, continue, stop, and where a run stands.

Moved out of ``api/platform/agent_mode/v1/views.py`` unchanged in behaviour.
The app's schema must already be bound.
"""

from __future__ import annotations

import logging

from django.db import IntegrityError, transaction

from zango.apps.agent_mode.config import load_config
from zango.apps.agent_mode.models import (
    TERMINAL_STATUSES,
    AgentRequirement,
    AgentRun,
    AgentRunEvent,
    RunStatus,
    TriggerKind,
)

from .common import in_tenant, queue_name


log = logging.getLogger(__name__)


def in_flight_run():
    """The app's run that still holds its single run slot, or None."""
    return (
        AgentRun.objects.exclude(status__in=list(TERMINAL_STATUSES))
        .order_by("-queued_at")
        .first()
    )


def close_if_abandoned(run) -> bool:
    """Close a stopped run no worker is finishing; never fails the request."""
    try:
        from zango.apps.agent_mode.liveness import close_if_abandoned as _close

        return _close(run)
    except Exception:  # noqa: BLE001
        log.exception("agent_mode: could not check a stopped run")
        return False


def current_phase(run) -> str:
    """Coarse stage for the progress timeline, from the newest event."""
    if run.status in TERMINAL_STATUSES:
        return "done"
    return (
        AgentRunEvent.objects.filter(run_id=run.id)
        .order_by("-seq")
        .values_list("phase", flat=True)
        .first()
        or "preparing"
    )


def start_run(
    tenant,
    *,
    requirement_uuid,
    data: dict,
    user_label: str,
    trigger_kind: str = TriggerKind.UI,
):
    """Build the app from an approved requirement."""
    from django.conf import settings as dj

    from zango.api.platform.agent_mode.v1.serializers import AgentRunCreateSerializer
    from zango.apps.agent_mode.availability import probe
    from zango.apps.agent_mode.tasks import agent_run_executor

    status_probe = probe(tenant)
    if not status_probe["available"]:
        return 409, {
            "message": "Agent Mode is not available for this app.",
            "reasons": status_probe["reasons"],
            "checks": status_probe["checks"],
        }

    # A run is built from an approved requirement: its app spec is
    # what the build skill works from.
    if not requirement_uuid:
        return 400, {"message": "A build starts from an approved requirement."}
    requirement = AgentRequirement.objects.filter(object_uuid=requirement_uuid).first()
    if requirement is None:
        return 404, {"message": "requirement not found"}
    if not requirement.can_build:
        return 409, {
            "message": ("This requirement must be approved before it can be built."),
            "status": requirement.status,
        }
    data = dict(data)
    template = requirement.template if requirement.template_slug else None
    if template is None or not template.is_yaml:
        return 409, {
            "message": (
                "This requirement has no app spec to build from. "
                "Start a new requirement: it is written as an app "
                "spec and built from it."
            ),
        }
    # The executor writes the approved journey to a file and
    # builds the ask around it (template_build.py); a real
    # program's journey runs past the inline prompt limit.
    data["prompt"] = f"Build the approved {template.name} journey."
    serializer = AgentRunCreateSerializer(data=data)

    if not serializer.is_valid():
        return 400, {"errors": serializer.errors}
    payload = serializer.validated_data

    in_flight = in_flight_run()
    if in_flight is not None:
        return 409, {
            "message": "A run is already in progress for this app.",
            "run_uuid": str(in_flight.object_uuid),
            "status": in_flight.status,
        }

    prompt = payload["prompt"]
    max_seconds = int(load_config().max_run_seconds)

    try:
        with transaction.atomic():
            from zango.apps.agent_mode.template_build import pin_version

            run = AgentRun.objects.create(
                prompt=prompt,
                title=(requirement.title if requirement else prompt[:80])[:255],
                requirement=requirement,
                # The build reads this version, never the live requirement (G1).
                requirement_version=pin_version(requirement),
                trigger_kind=trigger_kind,
                triggered_by=user_label,
                status=RunStatus.QUEUED,
                is_active=True,
                model=payload.get("model") or getattr(dj, "AGENT_MODE_MODEL", ""),
                effort=payload.get("effort") or getattr(dj, "AGENT_MODE_EFFORT", ""),
                permission_mode=getattr(
                    dj, "AGENT_MODE_PERMISSION_MODE", "acceptEdits"
                ),
                max_turns=payload.get("max_turns")
                or (getattr(dj, "AGENT_MODE_MAX_TURNS", 0) or None),
                max_budget_usd=payload.get("max_budget_usd")
                or getattr(dj, "AGENT_MODE_MAX_BUDGET_USD", None),
            )
    except IntegrityError:
        # The partial unique index is the real guard; the check above
        # is only UX and can lose a race.
        return 409, {"message": "A run is already in progress for this app."}

    def _dispatch():
        # After commit: ATOMIC_REQUESTS wraps the view, and the worker
        # polls the broker within milliseconds — dispatching inside the
        # transaction races the row's visibility.
        result = agent_run_executor.apply_async(
            args=[str(run.object_uuid), tenant.name],
            queue=queue_name(),
            soft_time_limit=max_seconds,
            time_limit=max_seconds + 300,
        )
        with in_tenant(tenant):
            AgentRun.objects.filter(pk=run.pk).update(
                celery_task_id=(result.id or "")[:64]
            )

    transaction.on_commit(_dispatch)
    return 201, {"uuid": str(run.object_uuid), "status": run.status}


# A successful run has nothing to continue.
RESUMABLE = {"failed", "timeout", "aborted", "partial"}


def can_resume(run) -> bool:
    return bool(run and run.is_terminal and run.status in RESUMABLE and run.session_id)


def resume_run(
    tenant, previous, *, user_label: str, trigger_kind: str = TriggerKind.RESUME
):
    """Continue an interrupted run (credits ran out, a timeout, an abort).

    Reuses the agent's session (forked, so the failed transcript stays intact),
    so it carries on with its own context instead of starting over.
    """
    from django.conf import settings as dj

    from zango.apps.agent_mode.availability import probe
    from zango.apps.agent_mode.tasks import agent_run_executor

    if not previous.is_terminal:
        return 409, {"message": "That run is still going."}
    if previous.status not in RESUMABLE:
        return 409, {"message": (f"A {previous.status} run has nothing to resume.")}
    if not previous.session_id:
        return 409, {
            "message": (
                "This run has no agent session recorded, so it "
                "cannot be continued. Start a new build instead."
            )
        }

    status_probe = probe(tenant)
    if not status_probe["available"]:
        return 409, {
            "message": "Agent Mode is not available for this app.",
            "reasons": status_probe["reasons"],
        }

    in_flight = in_flight_run()
    if in_flight is not None:
        return 409, {
            "message": "A run is already in progress for this app.",
            "run_uuid": str(in_flight.object_uuid),
        }

    max_seconds = int(load_config().max_run_seconds)
    try:
        with transaction.atomic():
            run = AgentRun.objects.create(
                prompt=previous.prompt,
                title=previous.title,
                requirement=previous.requirement,
                requirement_version=previous.requirement_version,
                resumed_from=previous,
                trigger_kind=trigger_kind,
                triggered_by=user_label,
                status=RunStatus.QUEUED,
                is_active=True,
                model=previous.model,
                effort=previous.effort,
                permission_mode=previous.permission_mode,
                max_turns=previous.max_turns,
                max_budget_usd=previous.max_budget_usd
                or getattr(dj, "AGENT_MODE_MAX_BUDGET_USD", None),
            )
    except IntegrityError:
        return 409, {"message": "A run is already in progress for this app."}

    def _dispatch():
        result = agent_run_executor.apply_async(
            args=[str(run.object_uuid), tenant.name],
            queue=queue_name(),
            soft_time_limit=max_seconds,
            time_limit=max_seconds + 300,
        )
        with in_tenant(tenant):
            AgentRun.objects.filter(pk=run.pk).update(
                celery_task_id=(result.id or "")[:64]
            )

    transaction.on_commit(_dispatch)
    return 201, {
        "uuid": str(run.object_uuid),
        "status": run.status,
        "resumed_from": str(previous.object_uuid),
    }


def continue_run(tenant, run, *, skip: bool):
    """Go on with a build that paused for the user.

    ``skip=False`` re-checks what the build was waiting for and continues
    from the checkpoint when it is done; ``skip=True`` finishes without the
    checks that were waiting.
    """
    from django.utils import timezone

    from zango.apps.agent_mode.studio_build import StudioBuild
    from zango.apps.agent_mode.tasks import agent_run_continue

    if run.status != RunStatus.WAITING or not run.studio_checkpoint:
        return 409, {"message": "This build is not waiting for anything."}

    if not skip:
        missing = StudioBuild.from_checkpoint(run.studio_checkpoint).still_failing(
            run.pending_actions or []
        )
        if missing:
            return 409, {
                "message": "Not detected yet: "
                + "; ".join(a.get("title", "") for a in missing)
                + ".",
                "pending_actions": missing,
            }

    # Claim the run before dispatching, so a double click cannot start two workers.
    claimed = AgentRun.objects.filter(pk=run.pk, status=RunStatus.WAITING).update(
        status=RunStatus.SYNCING, resumed_at=timezone.now()
    )
    if not claimed:
        return 409, {"message": "This build is already continuing."}

    max_seconds = int(load_config().max_run_seconds)

    def _dispatch():
        result = agent_run_continue.apply_async(
            args=[str(run.object_uuid), tenant.name],
            kwargs={"skip": skip},
            queue=queue_name(),
            soft_time_limit=max_seconds,
            time_limit=max_seconds + 300,
        )
        with in_tenant(tenant):
            AgentRun.objects.filter(pk=run.pk).update(
                celery_task_id=(result.id or "")[:64]
            )

    transaction.on_commit(_dispatch)
    # 200, not 202: the classic panel grades only 200/201 as success
    # (tests/apps/agent_mode/test_api_status_codes.py).
    return 200, {"status": "syncing", "skip": skip}


def abort_run(run, *, user_label: str):
    """Stop a run: cooperative first; a waiting run (no worker) is closed here."""
    if run.is_terminal:
        return 200, {"status": run.status, "message": "already finished"}

    if run.status == RunStatus.WAITING:
        # No worker holds a waiting build: there is nobody to notice
        # the flag, so the run is closed here.
        run.finalize(
            RunStatus.ABORTED,
            error_type="AbortedWhileWaiting",
            error_message=f"Aborted by {user_label} while the build was waiting.",
        )
        return 200, {"status": run.status, "abort_requested": True}

    if run.abort_requested:
        # Asked again: the first stop may have gone to a worker that
        # is no longer there.
        close_if_abandoned(run)
        return 200, {"status": run.status, "abort_requested": True}

    run.abort_requested = True
    run.save(update_fields=["abort_requested", "modified_at"])

    # Note the correct FK kwarg: the analogous line in the
    # code_execution abort view passes `execution_uuid=`, which is not
    # a field, so its TypeError is swallowed and the row never lands.
    try:
        last_seq, last_phase = (
            AgentRunEvent.objects.filter(run_id=run.id)
            .order_by("-seq")
            .values_list("seq", "phase")
            .first()
        ) or (0, "")
        AgentRunEvent.objects.create(
            run=run,
            seq=last_seq + 1,
            # The stage the run is in, so the panel files it there.
            **({"phase": last_phase} if last_phase else {}),
            kind="sys",
            level="warn",
            message=f"Abort requested by {user_label}.",
        )
    except Exception:  # noqa: BLE001
        log.exception("agent_mode: failed to record abort event")

    return 200, {"status": run.status, "abort_requested": True}
