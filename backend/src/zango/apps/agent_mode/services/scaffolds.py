"""New apps: take the first ask, create the app on a worker, then hand off to the chat.

Moved out of ``api/platform/agent_mode_admin/v1/views.py`` unchanged in
behaviour. These run in the public schema (the app does not exist yet).
"""

from __future__ import annotations


MAX_PROMPT_CHARS = 10_000


def create_scaffold(
    *,
    prompt: str,
    reference: str = "",
    template_slug: str = "",
    app_name: str = "",
    documents: list,
    user_label: str = "",
    user=None,
):
    """Take the one-line ask; naming and app creation happen on a worker."""
    from django.conf import settings as dj
    from django.db import transaction

    from zango.apps.agent_mode.availability import probe
    from zango.apps.agent_mode.scaffold import state_payload
    from zango.apps.agent_mode.tasks import agent_app_scaffold
    from zango.apps.shared.agent_mode.models import (
        AgentAppScaffold,
        AgentScaffoldDocument,
    )

    status_probe = probe(None)
    if not status_probe["available"]:
        return 409, {
            "message": "Build with AI is not available on this platform.",
            "reasons": status_probe["reasons"],
        }

    prompt = (prompt or "").strip()
    reference = (reference or "").strip()[:64]
    direct = False

    # Starting from a template pins its current published version now,
    # so a publish during app creation cannot change what was chosen.
    template_version = None
    template_slug = (template_slug or "").strip().lower()
    if not template_slug:
        # An app started from scratch is written in the generic Zango
        # app spec, so it gets the same live preview as a template app.
        from zango.apps.shared.app_templates.services.generic import generic_version

        generic = generic_version()
        template_version = generic
        if generic is not None and reference:
            reference = ""  # its references are only examples to draft from
    if template_slug:
        from django.db.models import Q

        from zango.apps.shared.app_templates.models import AppTemplate, TemplateStatus
        from zango.apps.shared.app_templates.services.generic import GENERIC_SLUG

        template = (
            AppTemplate.objects.select_related("current_version")
            .filter(slug=template_slug, status=TemplateStatus.PUBLISHED)
            # Unlisted templates can't be started; the generic one always can.
            .filter(Q(listed=True) | Q(slug=GENERIC_SLUG))
            .first()
        )
        if template is None or template.current_version is None:
            return 400, {"message": "That template is not available."}
        template_version = template.current_version
        if reference and reference not in {
            r.get("id") for r in template_version.references or []
        }:
            return 400, {
                "message": "That reference journey is not part of the template."
            }
        if not prompt and not documents and template_version.is_direct:
            # Template mode: no brief. The app opens on the template's preview.
            direct = True
        elif not prompt:
            catalogue = template_version.catalogue or {}
            prompt = (
                catalogue.get("app_prompt_prefill") or f"A new {template.name} app."
            ).strip()
            if documents:
                prompt = f"{prompt} The details are in the documents I uploaded."
    elif documents and template_version is None:
        return 400, {"message": "Documents can be used with a template only."}

    if not prompt and not direct:
        return 400, {"message": "Describe what you want to build."}
    app_label = " ".join(str(app_name or "").split())[:120]
    if len(prompt) > MAX_PROMPT_CHARS:
        return 400, {"message": "That description is too long."}

    scaffold = AgentAppScaffold.objects.create(
        prompt=prompt,
        reference_id=reference if template_version else "",
        template_version=template_version,
        # The creator's name for the app (any template): no naming call.
        app_label=app_label,
        # Every new app opens on the HTML prototype; the creator changes the design in chat.
        preview_mode=(
            "open" if getattr(dj, "AGENT_MODE_OPEN_PROTOTYPE", True) else "kit"
        ),
        created_by_label=user_label,
        created_by_user=user if getattr(user, "pk", None) else None,
    )
    for doc in documents:
        AgentScaffoldDocument.objects.create(scaffold=scaffold, **doc.model_fields())

    def _dispatch():
        result = agent_app_scaffold.apply_async(
            args=[str(scaffold.object_uuid)],
            queue=getattr(dj, "AGENT_MODE_QUEUE", "") or None,
            soft_time_limit=600,
            time_limit=660,
        )
        AgentAppScaffold.objects.filter(pk=scaffold.pk).update(
            celery_task_id=(result.id or "")[:64]
        )

    # ATOMIC_REQUESTS wraps the view: dispatching inline would race
    # the worker against the row's visibility.
    transaction.on_commit(_dispatch)
    return 201, state_payload(scaffold)


def hand_off(scaffold_uuid):
    """Open the requirement conversation inside the new app once it is deployed.

    Idempotent: a scaffold that already has its requirement returns it.
    Must run inside a transaction (the scaffold row is locked).
    """
    from zango.apps.agent_mode.scaffold import (
        APP_FAILED,
        APP_READY,
        app_creation_state,
        handoff_requirement,
        state_payload,
    )
    from zango.apps.shared.agent_mode.models import AgentAppScaffold

    # Locked for the request: two tabs polling the same scaffold would
    # otherwise both see requirement_uuid unset and open two
    # conversations about the same ask.
    scaffold = (
        AgentAppScaffold.objects.select_for_update()
        .filter(object_uuid=scaffold_uuid)
        .first()
    )
    if scaffold is None:
        return 404, {"message": "not found"}

    if not scaffold.requirement_uuid:
        state, error = app_creation_state(scaffold)
        if state == APP_FAILED:
            return 409, {"message": "The app could not be created.", "detail": error}
        if state != APP_READY:
            return 409, {
                "message": "The app is still being created.",
                "app_state": state,
            }

    handoff_requirement(scaffold)
    return 201, state_payload(scaffold)
