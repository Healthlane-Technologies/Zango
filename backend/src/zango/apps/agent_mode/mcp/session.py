"""A build session as the calling agent sees it, and what it should do next.

Today the work is split across three objects (the scaffold that creates the
app, the requirement the analyst writes, the run that builds it). An agent
should not have to know that: every tool answers with this one payload, and
``next_action`` always says what to do.

    wait              poll again after retry_after_seconds
    answer_questions  answer `questions` / `open_decisions`, or reply to `message`
    review            the spec needs something before it can be approved (see `blocker`)
    approve           ready: call approve_and_build
    human_approval    ready, but this client may not approve: a person approves in the console
    wait_build        building: poll get_build_status
    user_action       the build paused for something only a person can do (see `pending_actions`)
    done              the app is live (see `app`)
    failed            it stopped (see `message`); `can_retry` says whether approve_and_build retries
    discarded         the change was dropped; the app keeps its current version

Messages are plain words, the way the console shows them to app creators:
progress, not stack traces.
"""

from __future__ import annotations

import logging

from django.db import transaction

from zango.apps.agent_mode.services.common import in_app

from . import config
from .errors import ToolError


log = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 6000

WAIT_SCAFFOLD = 5
WAIT_ANALYST = 8
WAIT_BUILD = 60

# Builds run for most of an hour. A chat client cannot speak to its person
# until its turn ends, so it should not sit in one turn polling all that time.
POLLING_ADVICE = (
    "Builds take a while. In a chat with a person: share the new milestones, "
    "check again for at most about 3 minutes, then end your turn saying the "
    "build is running and they can ask you for an update any time. Running "
    "unattended: poll every retry_after_seconds and pass progress.cursor back "
    "as `since`, so you only report what is new."
)


def get_session(caller, session_id):
    """The caller's session, or ToolError as if it did not exist."""
    import uuid

    from zango.apps.shared.agent_mode.models import McpBuildSession

    try:
        key = uuid.UUID(str(session_id))
    except (TypeError, ValueError):
        raise ToolError(f"No session with id {session_id}.")
    session = (
        McpBuildSession.objects.select_related("scaffold")
        .filter(object_uuid=key, user=caller.user)
        .first()
    )
    if session is not None and caller.is_api_key and session.client_id != caller.client_id:
        session = None  # another key's session, same service user
    if session is None:
        raise ToolError(f"No session with id {session_id}.")
    if session.app_uuid and caller.allowed_apps is not None:
        from .access import visible_apps

        if not visible_apps(caller).filter(uuid=session.app_uuid).exists():
            raise ToolError(f"No session with id {session_id}.")
    return session


def _base(session, request) -> dict:
    return {
        "session_id": str(session.object_uuid),
        "kind": session.kind,
        "title": session.title,
        "app": None,
        "stage": "describe",
        "next_action": "wait",
        "message": "",
        "questions": [],
        "open_decisions": [],
        "spec": None,
        "preview": None,
        "build": None,
        "pending_actions": [],
        "blocker": None,
        "can_retry": False,
        "retry_after_seconds": None,
        "console_url": (
            f"{config.base_url(request)}/console/apps/{session.app_uuid}/agent"
            if session.app_uuid
            else f"{config.base_url(request)}/console/apps"
        ),
    }


def _advance_scaffold(session) -> tuple[str, str]:
    """Move a new-app session from the scaffold to its requirement once the app exists.

    Returns (state, message): state is "pending", "ready" or "failed".
    """
    from zango.apps.agent_mode.scaffold import APP_FAILED, APP_READY, app_creation_state
    from zango.apps.agent_mode.services.scaffolds import hand_off

    scaffold = session.scaffold
    scaffold.refresh_from_db()
    if scaffold.app_uuid and not session.app_uuid:
        session.app_uuid = scaffold.app_uuid
        session.title = session.title or scaffold.app_label or scaffold.app_name
        session.save(update_fields=["app_uuid", "title", "modified_at"])
        _give_access(session)
    if scaffold.requirement_uuid:
        state = APP_READY
    elif scaffold.app_uuid:
        state, _error = app_creation_state(scaffold)
    else:
        state = "pending"
    if scaffold.error_message:
        state = APP_FAILED

    if state == APP_FAILED:
        return (
            "failed",
            "The app could not be created. Try again, or open the console to see what happened.",
        )
    if state != APP_READY:
        return "pending", (
            "Creating the app."
            if scaffold.app_uuid
            else "Choosing a name and setting up the app."
        )

    if not scaffold.requirement_uuid:
        with transaction.atomic():
            code, payload = hand_off(scaffold.object_uuid)
        if code not in (200, 201):
            return "pending", payload.get("message", "Creating the app.")
        scaffold.refresh_from_db()
    session.requirement_uuid = scaffold.requirement_uuid
    session.app_uuid = scaffold.app_uuid
    session.title = session.title or scaffold.app_label or scaffold.app_name
    session.save(update_fields=["requirement_uuid", "app_uuid", "title", "modified_at"])
    return "ready", ""


def _give_access(session) -> None:
    """The person who created an app over MCP can open it in the console too.

    A superadmin already sees every app; anyone else gets it added to their
    platform user, as if they had been given it.
    """
    from zango.apps.shared.tenancy.models import TenantModel

    platform_user = getattr(session.user, "platform_user", None)
    if platform_user is None or platform_user.is_superadmin:
        return
    tenant = TenantModel.objects.filter(uuid=session.app_uuid).first()
    if tenant is not None:
        platform_user.apps.add(tenant)


def _app_ref(tenant) -> dict:
    return {"id": str(tenant.uuid), "name": tenant.name}


def _last_assistant(requirement):
    from zango.apps.agent_mode.models import MessageRole

    return (
        requirement.messages.filter(role=MessageRole.ASSISTANT).order_by("-seq").first()
    )


def _unanswered_questions(requirement) -> list:
    """The analyst's questions the person has not answered yet, even mid-turn.

    The analyst posts its questions (with a first draft) and then keeps working on
    the screens for minutes. The questions are real the moment they are posted, so
    they must not wait for the turn to finish.
    """
    last = requirement.messages.order_by("-seq").first()
    if last is None or last.role != "assistant" or not last.is_question:
        return []
    return list(last.questions or [])


def _clip(text: str) -> str:
    text = (text or "").strip()
    if len(text) <= MAX_MESSAGE_CHARS:
        return text
    return (
        text[:MAX_MESSAGE_CHARS].rsplit("\n", 1)[0]
        + "\n… (shortened; read the full spec with get_spec)"
    )


def _spec_summary(requirement) -> dict | None:
    if not (requirement.spec_markdown or "").strip():
        return None
    issues = requirement.validation_issues or []
    return {
        "format": requirement.spec_format,
        "version": requirement.spec_version,
        "is_draft": bool(requirement.spec_is_draft),
        "revision": requirement.draft_revision,
        "errors": sum(1 for i in issues if i.get("level") == "error"),
        "warnings": sum(1 for i in issues if i.get("level") == "warning"),
        "flags": len(requirement.spec_flags or []),
    }


def _approvable(requirement):
    """(ok, blocker): whether approve_and_build would go through now."""
    from zango.apps.agent_mode.template_spec import approval_problem

    problem = approval_problem(requirement)
    if problem is None:
        return True, None
    code, payload = problem
    # A finished draft is committed by approve_and_build itself ("Commit for build").
    if requirement.spec_is_draft and "still a draft" in payload.get("message", ""):
        return True, None
    return False, {
        "message": payload.get("message", ""),
        "issues": payload.get("issues") or [],
    }


def _run_state(out, run, tenant, request, caller, since=None, kind="new_app"):
    from zango.apps.agent_mode.models import RunStatus
    from zango.apps.agent_mode.services.runs import close_if_abandoned, current_phase

    close_if_abandoned(run)
    run.refresh_from_db()
    user_status = (run.studio_report or {}).get("user_status") or {}
    out["build"] = {
        "run_id": str(run.object_uuid),
        "status": run.status,
        "phase": current_phase(run),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "ended_at": run.ended_at.isoformat() if run.ended_at else None,
        "state": user_status.get("state"),
    }
    if run.status in (RunStatus.QUEUED, RunStatus.RUNNING, RunStatus.SYNCING):
        from .progress import progress, status_line

        try:
            p = progress(run, kind=kind, since=since)
            message = status_line(p)
        except Exception:  # noqa: BLE001 - progress is a nicety, never fail a status call
            log.exception("agent_mode mcp: could not read build progress")
            p, message = None, "Building the app."
        out.update(
            stage="build",
            next_action="wait_build",
            message=message,
            retry_after_seconds=WAIT_BUILD,
            polling_advice=POLLING_ADVICE,
        )
        if p is not None:
            out["progress"] = p
        return
    if run.status == RunStatus.WAITING:
        out.update(
            stage="build",
            next_action="user_action",
            message="The build is waiting for something only a person can do. "
            "Do what pending_actions describes, then call continue_build.",
            pending_actions=[
                {
                    k: a.get(k)
                    for k in ("id", "kind", "title", "detail", "how")
                    if a.get(k)
                }
                for a in run.pending_actions or []
            ],
        )
        return
    # The chat card (studio_status.user_status) says whether people can use the app yet:
    # "building" = a core step (bring-up, sign-in, opening a page, creating a record) still
    # fails, so it is not done, whatever the run's own status.
    usable = user_status.get("state") != "building"
    if run.status in (RunStatus.SUCCESS, RunStatus.PARTIAL) and usable:
        from .handover import access_payload

        out.update(
            stage="live",
            next_action="done",
            message=user_status.get("headline")
            or "Your app is ready. Sign in with one of the test users.",
            app={**out["app"], **access_payload(tenant, run, request)},
        )
        if user_status.get("body"):
            out["message"] += "\n" + user_status["body"]
        return
    from zango.apps.agent_mode.services.runs import can_resume

    resumable = can_resume(run)
    if not usable:
        out.update(
            stage="build",
            next_action="failed",
            message=(user_status.get("headline") or "The app isn't ready yet.")
            + (("\n" + user_status["body"]) if user_status.get("body") else "")
            + "\nOne of the essential steps still fails. "
            + (
                "approve_and_build runs another round of fixes from where the build stopped."
                if resumable
                else "Open the console to see the build report."
            ),
            can_retry=resumable,
        )
        out["build"]["resumable"] = resumable
        return
    out.update(
        stage="build",
        next_action="failed",
        message="The build stopped before the app was ready. "
        + (
            "approve_and_build carries on from where it stopped."
            if resumable
            else "approve_and_build starts it again."
        ),
        can_retry=True,
    )
    out["build"]["resumable"] = resumable


def describe(caller, session, request, *, since=None) -> dict:
    """Everything the calling agent needs to decide its next step."""
    from zango.apps.agent_mode.models import (
        AgentRequirement,
        AgentRun,
        RequirementStatus,
    )
    from zango.apps.shared.tenancy.models import TenantModel

    out = _base(session, request)

    if session.scaffold_id and not session.requirement_uuid:
        state, message = _advance_scaffold(session)
        out["console_url"] = _base(session, request)["console_url"]
        if session.app_uuid:
            tenant = TenantModel.objects.filter(uuid=session.app_uuid).first()
            if tenant is not None:
                out["app"] = _app_ref(tenant)
        if state == "failed":
            out.update(next_action="failed", message=message)
            return out
        if state == "pending":
            out.update(
                next_action="wait", message=message, retry_after_seconds=WAIT_SCAFFOLD
            )
            return out

    tenant = TenantModel.objects.filter(uuid=session.app_uuid).first()
    if tenant is None:
        out.update(next_action="failed", message="The app no longer exists.")
        return out
    out["app"] = _app_ref(tenant)

    with in_app(tenant):
        requirement = AgentRequirement.objects.filter(
            object_uuid=session.requirement_uuid
        ).first()
        if requirement is None:
            out.update(
                next_action="failed",
                message="This session's requirement no longer exists.",
            )
            return out

        out["spec"] = _spec_summary(requirement)
        # No link while the analyst is still writing: the prototype is about to
        # change, and a link made now would be out of date by the time it is opened.
        out["preview"] = (
            None
            if requirement.is_thinking
            else _preview(request, tenant, requirement, session)
        )

        run = None
        if requirement.status == RequirementStatus.APPROVED:
            run = (
                AgentRun.objects.filter(object_uuid=session.run_uuid).first()
                if session.run_uuid
                else None
            ) or requirement.runs.order_by("-queued_at").first()
            if run is not None and str(run.object_uuid) != str(session.run_uuid or ""):
                session.run_uuid = run.object_uuid
                session.save(update_fields=["run_uuid", "modified_at"])
        if run is not None:
            _run_state(
                out, run, tenant, request, caller, since=since, kind=session.kind
            )
            return out

        if requirement.status == RequirementStatus.ABANDONED:
            out.update(
                stage="discarded",
                next_action="discarded",
                message="This change was discarded. The app keeps its current version.",
            )
            return out

        stage = "review" if requirement.status == RequirementStatus.READY else "clarify"
        if requirement.status == RequirementStatus.APPROVED:
            stage = "approved"
        out["stage"] = stage

        if requirement.is_thinking:
            waiting = _unanswered_questions(requirement)
            out.update(
                next_action="wait",
                message=(
                    "The analyst is working on it. A preview link comes with the "
                    "next update, once it has finished, so it opens the final design."
                ),
                retry_after_seconds=WAIT_ANALYST,
            )
            if waiting:
                # Show these to the person now; they can answer as soon as the
                # analyst has finished its turn (a reply is refused until then).
                out["questions"] = waiting
                out["message"] = (
                    "The analyst has questions for the person (see `questions`) and is "
                    "still finishing the screens. Show the questions to them now, in "
                    "full, and let them choose. Do not answer them yourself or make up "
                    "your own questions. Answer with answer_questions once next_action "
                    "says so (about a minute or two)."
                )
            return out

        last = _last_assistant(requirement)
        out["message"] = _clip(last.content if last else "")
        if requirement.error_message:
            out["message"] = (
                "The analyst could not finish its last reply. Send a message with "
                "answer_questions to try again."
            )
            out["next_action"] = "answer_questions"
            return out

        if requirement.status == RequirementStatus.APPROVED:
            _ready_to_build(out, caller)
            return out

        questions = (
            list(last.questions or []) if last is not None and last.is_question else []
        )
        decisions = [
            {
                k: d.get(k)
                for k in ("id", "path", "question", "options", "recommended", "why")
                if k in d
            }
            for d in requirement.open_decisions or []
        ]
        out["questions"] = questions
        out["open_decisions"] = decisions
        if questions or decisions:
            out["next_action"] = "answer_questions"
            return out
        if not out["spec"]:
            # The analyst replied without questions or a spec yet: the caller replies in words.
            out["next_action"] = "answer_questions"
            return out

        ok, blocker = _approvable(requirement)
        if not ok:
            out.update(next_action="review", blocker=blocker)
            if not out["message"]:
                out["message"] = blocker["message"]
            return out
        _ready_to_build(out, caller)
        return out


def _ready_to_build(out, caller) -> None:
    from .config import SCOPE_APPROVE

    if caller.has(SCOPE_APPROVE):
        out["next_action"] = "approve"
    else:
        out["next_action"] = "human_approval"
        out["message"] = (
            (out["message"] + "\n\n") if out["message"] else ""
        ) + "Ready to build. A person approves it in the console (console_url)."


def _preview(request, tenant, requirement, session) -> dict | None:
    from .preview_links import make_link

    link = make_link(request, app_uuid=tenant.uuid, requirement=requirement)
    if link is None:
        return None
    if session.kind == "change":
        baseline = make_link(
            request, app_uuid=tenant.uuid, requirement=requirement, baseline=True
        )
        if baseline:
            link["baseline_url"] = baseline["url"]
    return link
