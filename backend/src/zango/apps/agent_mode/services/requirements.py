"""Phase 1 — requirement gathering: start, reply, edit the spec, approve, discard.

Moved out of ``api/platform/agent_mode/v1/views.py`` unchanged in behaviour:
the same checks, messages and status codes, so the console sees no change.
The app's schema must already be bound.
"""

from __future__ import annotations

from django.db import transaction

from zango.apps.agent_mode.models import AgentRequirement, AgentRequirementDocument

from .common import in_tenant, queue_name


def dispatch_turn(requirement, tenant):
    """Queue one analyst turn after the outer transaction commits."""
    from django.conf import settings as dj

    from zango.apps.agent_mode.prototype import is_drafting
    from zango.apps.agent_mode.tasks import agent_requirement_turn

    seconds = 600
    if requirement.preview_mode == "open" and is_drafting(requirement.prototype_parts):
        # An open prototype's first draft (or the rest of it) writes many screens in one turn.
        seconds = int(getattr(dj, "AGENT_MODE_OPEN_FIRST_TURN_SECONDS", 1500) or 1500)

    def _go():
        result = agent_requirement_turn.apply_async(
            args=[str(requirement.object_uuid), tenant.name],
            queue=queue_name(),
            soft_time_limit=seconds,
            time_limit=seconds + 60,
        )
        with in_tenant(tenant):
            AgentRequirement.objects.filter(pk=requirement.pk).update(
                celery_task_id=(result.id or "")[:64]
            )

    transaction.on_commit(_go)


def seed_preview_mode(requirement, asked) -> None:
    """Open prototype or kit preview for a new (template) requirement.

    Open unless the platform switch is off: the creator changes the design in chat, there is
    no design choice. A change starts from the last approved requirement's prototype.
    """
    from django.conf import settings as dj

    from zango.apps.agent_mode.models import RequirementStatus

    if not getattr(dj, "AGENT_MODE_OPEN_PROTOTYPE", True):
        return
    previous = (
        AgentRequirement.objects.filter(status=RequirementStatus.APPROVED)
        .order_by("-approved_at", "-created_at")
        .only("preview_mode", "prototype_parts", "prototype_hash", "prototype_revision")
        .first()
    )
    from zango.apps.agent_mode.template_mode import is_direct

    template = requirement.template if requirement.template_slug else None
    requirement.preview_mode = "open"
    if previous and previous.prototype_parts:
        requirement.prototype_parts = dict(previous.prototype_parts)
        requirement.prototype_hash = previous.prototype_hash
        # The console shows "No prototype yet" for revision 0: a change starts on the approved
        # prototype, so it starts on that prototype's revision (never 0 while there are parts).
        requirement.prototype_revision = previous.prototype_revision or 1
    elif is_direct(template) and not requirement.prototype_parts:
        from zango.apps.agent_mode.prototype_kit import open_spec

        requirement.prototype_parts = dict(template.prototype_parts)
        requirement.prototype_hash = template.prototype_hash
        requirement.prototype_revision = requirement.prototype_revision or 1
        if requirement.spec_markdown:
            requirement.spec_markdown = open_spec(
                requirement.spec_markdown, requirement.prototype_parts
            ).strip()


def append_user_message(requirement, content: str, focus=None):
    from zango.apps.agent_mode.models import AgentRequirementMessage, MessageRole

    next_seq = (
        requirement.messages.order_by("-seq").values_list("seq", flat=True).first() or 0
    ) + 1
    return AgentRequirementMessage.objects.create(
        requirement=requirement,
        seq=next_seq,
        role=MessageRole.USER,
        content=content,
        preview_focus=focus or {},
    )


def create_requirement(
    tenant,
    *,
    prompt: str,
    documents: list,
    reference: str = "",
    preview_mode=None,
    focus=None,
    user_label: str = "",
):
    """Start gathering requirements (a new app's first one, or a change).

    ``documents`` are already-extracted uploads (``documents.extract_all``);
    ``focus`` is already cleaned (``preview_focus.clean_focus``).
    """
    from zango.apps.agent_mode.availability import probe
    from zango.apps.agent_mode.documents import wants_draft
    from zango.apps.agent_mode.requirements import MAX_MESSAGE_CHARS
    from zango.apps.agent_mode.template_binding import seed_from_binding

    status_probe = probe(tenant)
    if not status_probe["available"]:
        return 409, {
            "message": "Agent Mode is not available for this app.",
            "reasons": status_probe["reasons"],
        }

    prompt = (prompt or "").strip()
    if not prompt and documents:
        prompt = "The change is described in the documents I uploaded."
    if not prompt:
        return 400, {"message": "Describe what you want to build."}
    if len(prompt) > MAX_MESSAGE_CHARS:
        return 400, {"message": "That description is too long."}

    with transaction.atomic():
        requirement = AgentRequirement(
            initial_prompt=prompt,
            title=prompt[:80],
            created_by_label=user_label,
            is_thinking=True,
        )
        # An app built on a template stays on it: the change request
        # starts from the journey it was last approved on. An app
        # with no template is written in the generic app spec.
        bound = seed_from_binding(requirement, tenant)
        if documents and not bound:
            return 400, {"message": "Documents can be used on template apps only."}
        if bound:
            reference = (reference or "").strip()[:64]
            known = {r["id"] for r in requirement.template.references}
            if reference and reference not in known:
                return 400, {
                    "message": "That reference journey is not part of the template."
                }
            requirement.reference_id = reference
            requirement.mode = (
                "draft" if wants_draft(prompt, len(documents)) else "interview"
            )
            seed_preview_mode(requirement, preview_mode)
        requirement.save()

        # What the user pointed at in the preview starts the change.
        first = append_user_message(requirement, prompt, focus)
        for doc in documents:
            AgentRequirementDocument.objects.create(
                requirement=requirement, message=first, **doc.model_fields()
            )

    dispatch_turn(requirement, tenant)
    return 201, {"uuid": str(requirement.object_uuid), "status": requirement.status}


def post_message(
    tenant, requirement, *, content: str, answers=None, documents=(), focus=None
):
    """The user replies (text, decision answers, files); the analyst takes another turn."""
    from zango.apps.agent_mode.documents import MAX_REQUIREMENT_FILES
    from zango.apps.agent_mode.requirements import MAX_MESSAGE_CHARS
    from zango.apps.agent_mode.template_spec import decisions_message

    if not requirement.is_open:
        return 409, {"message": f"This requirement is {requirement.status}."}
    if requirement.is_thinking:
        return 409, {"message": "The agent is still replying."}

    documents = list(documents or [])
    if documents and (
        requirement.documents.count() + len(documents) > MAX_REQUIREMENT_FILES
    ):
        return 400, {
            "message": f"An app can have at most {MAX_REQUIREMENT_FILES} files."
        }

    # Answers to the Review tab's open decisions arrive as one batch.
    content, answered = decisions_message(content or "", answers)
    if not content and documents:
        content = "Files for reference."
    if not content:
        return 400, {"message": "Message is empty."}
    if len(content) > MAX_MESSAGE_CHARS:
        return 400, {"message": "Message too long."}

    with transaction.atomic():
        message = append_user_message(requirement, content, focus)
        for doc in documents:
            AgentRequirementDocument.objects.create(
                requirement=requirement, message=message, **doc.model_fields()
            )
        requirement.is_thinking = True
        requirement.error_message = ""
        update = ["is_thinking", "error_message", "modified_at"]
        if answered:
            requirement.open_decisions = [
                d
                for d in requirement.open_decisions or []
                if d.get("id") not in answered
            ]
            update.append("open_decisions")
        requirement.save(update_fields=update)

    dispatch_turn(requirement, tenant)
    # 200, not 202: the panel's useApi hook treats only 200/201 as
    # success, so a 202 surfaced to the user as "Server Error" even
    # though the turn had been queued.
    return 200, {"status": requirement.status}


def save_spec_text(requirement, text: str):
    """The user replaces the whole spec (Markdown, or the template's YAML)."""
    from zango.apps.agent_mode.models import RequirementStatus, SpecSource
    from zango.apps.agent_mode.template_spec import analyse

    if requirement.status == RequirementStatus.APPROVED:
        return 409, {"message": "This requirement is already approved."}
    if requirement.is_thinking:
        return 409, {
            "message": "The agent is still working on this spec. Try again in a moment."
        }

    markdown = (text or "").strip()
    if not markdown:
        return 400, {"message": "Spec is empty."}

    template = requirement.template if requirement.template_slug else None
    if template is not None and template.is_yaml:
        from zango.apps.shared.app_templates.services.spec.validate import (
            structural_errors,
            validate_text,
        )

        _, issues = validate_text(markdown, template)
        broken = structural_errors(issues)
        if broken:
            return 400, {
                "message": "The spec does not fit the template.",
                "issues": broken,
            }

    previous = requirement.spec_markdown
    requirement.record_spec(markdown, source=SpecSource.USER)
    if requirement.status == RequirementStatus.GATHERING:
        requirement.status = RequirementStatus.READY
    analyse(requirement, previous)
    requirement.save()
    return 200, {
        "spec_version": requirement.spec_version,
        "status": requirement.status,
    }


def approve(requirement, *, user_label: str, commit: bool = False, base_revision=None):
    """Lock the spec and enable building.

    ``commit``: a template draft the user is happy with is finalized and
    approved in one step ("Commit for build").
    """
    from django.utils import timezone

    from zango.apps.agent_mode.models import RequirementStatus
    from zango.apps.agent_mode.template_spec import approval_problem, commit_draft

    if commit:
        problem = commit_draft(requirement, base_revision)
        if problem is not None:
            return problem

    problem = approval_problem(requirement)
    if problem is not None:
        return problem

    requirement.status = RequirementStatus.APPROVED
    requirement.approved_at = timezone.now()
    requirement.approved_by = user_label
    requirement.save(
        update_fields=[
            "status",
            "approved_at",
            "approved_by",
            "modified_at",
        ]
    )
    return 200, {"status": requirement.status, "can_build": requirement.can_build}


def discard(requirement):
    """Drop a change that was never approved; the app keeps its current version."""
    from zango.apps.agent_mode.models import RequirementStatus
    from zango.apps.agent_mode.prototype_changes import current_app_requirement

    if requirement.status == RequirementStatus.APPROVED:
        return 400, {"message": "This change was approved, so it can't be discarded."}
    if requirement.is_thinking:
        return 409, {
            "message": "The agent is still working on it. Try again in a moment."
        }
    if current_app_requirement(requirement) is None:
        return 400, {
            "message": "This is the app's first version: there is nothing to go back to."
        }
    requirement.status = RequirementStatus.ABANDONED
    requirement.save(update_fields=["status"])
    return 200, {"status": requirement.status}
