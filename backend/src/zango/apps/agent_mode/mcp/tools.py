"""The MCP tools: the console's app-building workflow, one call per step.

Every tool that touches a session answers with the session payload
(``session.describe``), so the calling agent always learns what to do next
without a second call. Each tool needs one OAuth scope; the server checks it,
rate-limits and audits the call before the tool runs.
"""

from __future__ import annotations

import base64
import binascii
import json

from dataclasses import dataclass, field
from typing import Callable

from . import config
from .access import tenant_for, visible_apps
from .errors import ToolError, from_service
from .session import describe, get_session


@dataclass
class Ctx:
    caller: object
    request: object
    # Filled in by tools so the audit row says which app/session a call was about.
    app_uuid: str | None = None
    session_uuid: str | None = None


@dataclass
class Tool:
    name: str
    title: str
    description: str
    scope: str
    input_schema: dict
    fn: Callable
    read_only: bool = False
    destructive: bool = False
    rate: str = "default"  # default | create | approve | credentials
    extra: dict = field(default_factory=dict)

    def listing(self) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.read_only,
                "openWorldHint": False,
            },
        }


REGISTRY: dict[str, Tool] = {}


def tool(name, *, title, description, scope, props=None, required=(), **kw):
    def register(fn):
        REGISTRY[name] = Tool(
            name=name,
            title=title,
            description=description.strip(),
            scope=scope,
            input_schema={
                "type": "object",
                "properties": props or {},
                "required": list(required),
                "additionalProperties": False,
            },
            fn=fn,
            **kw,
        )
        return fn

    return register


SESSION_ID = {
    "type": "string",
    "description": "The session_id a previous tool returned.",
}
APP_ID = {
    "type": "string",
    "description": "The app's id (from list_apps or a session's app.id).",
}
DOCUMENTS = {
    "type": "array",
    "description": "Requirement documents: PDF, DOCX, XLSX, text or images, at most 10 and 25 MB in all.",
    "items": {
        "type": "object",
        "properties": {
            "name": {
                "type": "string",
                "description": "File name with its extension, e.g. brief.pdf",
            },
            "content_base64": {
                "type": "string",
                "description": "The file's bytes, base64-encoded.",
            },
        },
        "required": ["name", "content_base64"],
        "additionalProperties": False,
    },
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _session_view(ctx, session) -> dict:
    ctx.session_uuid = str(session.object_uuid)
    if session.app_uuid:
        ctx.app_uuid = str(session.app_uuid)
    return describe(ctx.caller, session, ctx.request)


def _documents(raw) -> list:
    """Decode and extract uploaded documents, or ToolError."""
    from zango.apps.agent_mode.documents import DocumentError, extract_all

    files = []
    for item in raw or []:
        if not isinstance(item, dict):
            raise ToolError("Each document needs a name and content_base64.")
        name = str(item.get("name") or "").strip()
        try:
            data = base64.b64decode(
                str(item.get("content_base64") or ""), validate=True
            )
        except (binascii.Error, ValueError):
            raise ToolError(f"{name or 'A document'} is not valid base64.")
        if not name or not data:
            raise ToolError("Each document needs a name and some content.")
        files.append((name, data))
    try:
        return extract_all(files)
    except DocumentError as exc:
        raise ToolError(str(exc))


def _session_requirement(ctx, session_id):
    """(session, tenant) for a session whose requirement exists; schema NOT bound."""
    from zango.apps.shared.tenancy.models import TenantModel

    session = get_session(ctx.caller, session_id)
    ctx.session_uuid = str(session.object_uuid)
    if not session.requirement_uuid:
        # A new app still being created: moving it on may open the requirement now.
        describe(ctx.caller, session, ctx.request)
        session.refresh_from_db()
    if not session.requirement_uuid:
        raise ToolError(
            "The app is still being created. Call get_session until next_action changes.",
            data={"next_action": "wait"},
        )
    tenant = TenantModel.objects.filter(uuid=session.app_uuid).first()
    if tenant is None:
        raise ToolError("The app no longer exists.")
    ctx.app_uuid = str(tenant.uuid)
    return session, tenant


def _load_requirement(session):
    from zango.apps.agent_mode.models import AgentRequirement

    requirement = AgentRequirement.objects.filter(
        object_uuid=session.requirement_uuid
    ).first()
    if requirement is None:
        raise ToolError("This session's requirement no longer exists.")
    return requirement


def _check(code_payload):
    code, payload = code_payload
    if code not in (200, 201):
        raise from_service(code, payload)
    return payload


# ---------------------------------------------------------------------------
# Start
# ---------------------------------------------------------------------------


@tool(
    "list_templates",
    title="List app templates",
    description="""
Templates a new app can start from. Pass a template's `slug` to create_app as
template_slug; `references` are example journeys you can name as `reference`.
Leave the template out to build from scratch.""",
    scope=config.SCOPE_READ,
    props={
        "category": {"type": "string", "description": "Only this category."},
        "query": {
            "type": "string",
            "description": "Words to match in the name or description.",
        },
    },
    read_only=True,
)
def list_templates(ctx, args):
    from zango.api.platform.app_templates.v1.serializers import template_summary
    from zango.api.platform.app_templates.v1.views import _published

    qs = _published()
    if args.get("category"):
        qs = qs.filter(category__iexact=str(args["category"]).strip())
    query = str(args.get("query") or "").strip().lower()
    out = []
    for template in qs:
        version = template.current_version
        summary = template_summary(template, version)
        text = " ".join(
            [
                summary["name"],
                summary["one_liner"],
                summary["category"],
                summary["catalogue"]["description"],
            ]
        ).lower()
        if query and query not in text:
            continue
        out.append(
            {
                "slug": summary["slug"],
                "name": summary["name"],
                "category": summary["category"],
                "one_liner": summary["one_liner"],
                "description": summary["catalogue"]["description"],
                "fits_when": summary["catalogue"]["fits_when"],
                "roles": summary["catalogue"]["roles"],
                "starts_without_brief": summary["launch"] == "direct",
                "references": [
                    {
                        "id": r.get("id"),
                        "title": r.get("title") or r.get("name") or r.get("id"),
                    }
                    for r in (version.references or [])
                ],
            }
        )
    return {"templates": out}


@tool(
    "list_apps",
    title="List apps",
    description="""
Apps you can work on, with the latest build session on each (if any). Use an
app's `id` with start_change, get_app_access or list_sessions.""",
    scope=config.SCOPE_READ,
    read_only=True,
)
def list_apps(ctx, args):
    from zango.apps.shared.agent_mode.models import McpBuildSession

    apps = list(visible_apps(ctx.caller).order_by("name")[:200])
    latest = {}
    for s in McpBuildSession.objects.filter(
        user=ctx.caller.user, app_uuid__in=[a.uuid for a in apps]
    ).order_by("-created_at"):
        latest.setdefault(str(s.app_uuid), str(s.object_uuid))
    return {
        "apps": [
            {
                "id": str(a.uuid),
                "name": a.name,
                "status": a.status,
                "latest_session_id": latest.get(str(a.uuid)),
            }
            for a in apps
        ]
    }


@tool(
    "create_app",
    title="Create a new app",
    description="""
Start a new app from a plain-language description. Returns at once with a
session; the app is created in the background. Then follow the session's
`next_action`: wait, answer the analyst's questions, review the preview,
approve. Use the same `idempotency_key` to retry safely without creating a
second app.""",
    scope=config.SCOPE_CREATE,
    props={
        "prompt": {
            "type": "string",
            "description": "What the app should do, in business language.",
        },
        "app_name": {
            "type": "string",
            "description": "The app's display name (optional; one is chosen otherwise).",
        },
        "template_slug": {
            "type": "string",
            "description": "Start from this template (list_templates).",
        },
        "reference": {
            "type": "string",
            "description": "A template reference journey id to draft from.",
        },
        "documents": DOCUMENTS,
        "idempotency_key": {
            "type": "string",
            "description": "Any string unique to this request.",
        },
    },
    rate="create",
)
def create_app(ctx, args):
    from zango.apps.agent_mode.services.scaffolds import create_scaffold
    from zango.apps.shared.agent_mode.models import (
        AgentAppScaffold,
        McpBuildSession,
        McpSessionKind,
    )

    key = str(args.get("idempotency_key") or "").strip()[:128]
    if key:
        existing = McpBuildSession.objects.filter(
            user=ctx.caller.user, client_id=ctx.caller.client_id, idempotency_key=key
        ).first()
        if existing is not None:
            return _session_view(ctx, existing)

    payload = _check(
        create_scaffold(
            prompt=str(args.get("prompt") or ""),
            reference=str(args.get("reference") or ""),
            template_slug=str(args.get("template_slug") or ""),
            app_name=str(args.get("app_name") or ""),
            documents=_documents(args.get("documents")),
            user_label=ctx.caller.label,
            user=ctx.caller.user,
        )
    )
    scaffold = AgentAppScaffold.objects.get(object_uuid=payload["uuid"])
    session = McpBuildSession.objects.create(
        kind=McpSessionKind.NEW_APP,
        user=ctx.caller.user,
        client_id=ctx.caller.client_id,
        client_name=ctx.caller.client_name[:255],
        scaffold=scaffold,
        title=(str(args.get("app_name") or "") or scaffold.prompt[:80])[:255],
        idempotency_key=key,
    )
    return _session_view(ctx, session)


@tool(
    "start_change",
    title="Change an existing app",
    description="""
Start a change request on an app that is already built. The analyst starts
from the app's current version and preview; the same loop follows (answer
questions, review the preview, approve and build).""",
    scope=config.SCOPE_WRITE,
    props={
        "app_id": APP_ID,
        "prompt": {
            "type": "string",
            "description": "The change, in business language.",
        },
        "documents": DOCUMENTS,
    },
    required=("app_id", "prompt"),
)
def start_change(ctx, args):
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.services.requirements import create_requirement
    from zango.apps.shared.agent_mode.models import McpBuildSession, McpSessionKind

    tenant = tenant_for(ctx.caller, args.get("app_id"))
    ctx.app_uuid = str(tenant.uuid)
    documents = _documents(args.get("documents"))
    with in_app(tenant):
        payload = _check(
            create_requirement(
                tenant,
                prompt=str(args.get("prompt") or ""),
                documents=documents,
                user_label=ctx.caller.label,
            )
        )
    session = McpBuildSession.objects.create(
        kind=McpSessionKind.CHANGE,
        user=ctx.caller.user,
        client_id=ctx.caller.client_id,
        client_name=ctx.caller.client_name[:255],
        app_uuid=tenant.uuid,
        requirement_uuid=payload["uuid"],
        title=str(args.get("prompt") or "")[:255],
    )
    return _session_view(ctx, session)


@tool(
    "list_sessions",
    title="List build sessions",
    description="Your build sessions, newest first, optionally for one app.",
    scope=config.SCOPE_READ,
    props={"app_id": APP_ID},
    read_only=True,
)
def list_sessions(ctx, args):
    from zango.apps.shared.agent_mode.models import McpBuildSession

    qs = McpBuildSession.objects.filter(user=ctx.caller.user)
    if ctx.caller.is_api_key:
        # Keys can share a service user; each sees only its own sessions.
        qs = qs.filter(client_id=ctx.caller.client_id)
    if args.get("app_id"):
        tenant = tenant_for(ctx.caller, args["app_id"])
        qs = qs.filter(app_uuid=tenant.uuid)
    visible = None
    if ctx.caller.allowed_apps is not None:
        visible = {
            str(u) for u in visible_apps(ctx.caller).values_list("uuid", flat=True)
        }
    out = []
    for s in qs.order_by("-created_at")[:50]:
        if visible is not None and s.app_uuid and str(s.app_uuid) not in visible:
            continue
        out.append(
            {
                "session_id": str(s.object_uuid),
                "kind": s.kind,
                "title": s.title,
                "app_id": str(s.app_uuid) if s.app_uuid else None,
                "created_at": s.created_at.isoformat(),
            }
        )
    return {"sessions": out}


# ---------------------------------------------------------------------------
# Requirement and review
# ---------------------------------------------------------------------------


@tool(
    "get_session",
    title="Get session status",
    description="""
Where a build session stands and what to do next (`next_action`). Poll this
while next_action is "wait", after `retry_after_seconds`.""",
    scope=config.SCOPE_READ,
    props={"session_id": SESSION_ID},
    required=("session_id",),
    read_only=True,
)
def get_session_tool(ctx, args):
    return _session_view(ctx, get_session(ctx.caller, args.get("session_id")))


def _compose_answers(questions: list, answers: dict) -> str:
    """The analyst's questions with the chosen answers, as the console sends them."""
    by_id = {q.get("id"): q for q in questions}
    unknown = [k for k in answers if k not in by_id]
    if unknown:
        raise ToolError(
            f"Unknown question id(s): {', '.join(unknown)}. Use the ids in `questions`.",
            data={"question_ids": list(by_id)},
        )
    lines = []
    for q in questions:
        value = answers.get(q.get("id"))
        if value is None:
            continue
        parts = value if isinstance(value, list) else [value]
        parts = [str(p).strip() for p in parts if str(p).strip()]
        lines.append(
            f"{q.get('question')}\n→ {', '.join(parts) if parts else 'not sure'}"
        )
    return "\n\n".join(lines)


@tool(
    "answer_questions",
    title="Answer the analyst",
    description="""
Reply to the requirement analyst: answer its `questions` by id (an option
label, a list of labels for multi-choice, or your own words), answer
`open_decisions` by id, and/or send a free-text `message` (also how you ask
for changes to the spec or the preview). Ask your human whenever the answer
is a business decision you can't take from what you already know.""",
    scope=config.SCOPE_WRITE,
    props={
        "session_id": SESSION_ID,
        "answers": {
            "type": "object",
            "description": "question id → chosen option label, list of labels, or free text.",
            "additionalProperties": {
                "anyOf": [
                    {"type": "string"},
                    {"type": "array", "items": {"type": "string"}},
                ]
            },
        },
        "decisions": {
            "type": "object",
            "description": "open decision id → your answer.",
            "additionalProperties": {"type": "string"},
        },
        "message": {
            "type": "string",
            "description": "Anything else to tell the analyst.",
        },
    },
    required=("session_id",),
)
def answer_questions(ctx, args):
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.services.requirements import post_message

    from .session import _last_assistant

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    with in_app(tenant):
        requirement = _load_requirement(session)
        parts = []
        answers = args.get("answers") or {}
        if answers:
            last = _last_assistant(requirement)
            questions = list(last.questions or []) if last is not None else []
            if not questions:
                raise ToolError(
                    "The analyst has no open questions; send a `message` instead."
                )
            parts.append(_compose_answers(questions, answers))
        if args.get("message"):
            parts.append(str(args["message"]).strip())

        decision_answers = []
        wanted = args.get("decisions") or {}
        if wanted:
            known = {d.get("id"): d for d in requirement.open_decisions or []}
            missing = [k for k in wanted if k not in known]
            if missing:
                raise ToolError(
                    f"Unknown decision id(s): {', '.join(missing)}.",
                    data={"decision_ids": list(known)},
                )
            decision_answers = [
                {
                    "id": k,
                    "question": known[k].get("question"),
                    "path": known[k].get("path"),
                    "answer": str(v),
                }
                for k, v in wanted.items()
            ]
        if not parts and not decision_answers:
            raise ToolError("Give answers, decisions or a message.")
        _check(
            post_message(
                tenant,
                requirement,
                content="\n\n".join(p for p in parts if p),
                answers=decision_answers,
            )
        )
    return _session_view(ctx, session)


@tool(
    "upload_document",
    title="Add requirement documents",
    description="""
Give the analyst documents (a brief, a process sheet, screenshots) for its
next turn, with an optional note on what to take from them.""",
    scope=config.SCOPE_WRITE,
    props={
        "session_id": SESSION_ID,
        "documents": DOCUMENTS,
        "message": {
            "type": "string",
            "description": "What the analyst should take from them.",
        },
    },
    required=("session_id", "documents"),
)
def upload_document(ctx, args):
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.services.requirements import post_message

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    documents = _documents(args.get("documents"))
    if not documents:
        raise ToolError("Add at least one document.")
    with in_app(tenant):
        requirement = _load_requirement(session)
        _check(
            post_message(
                tenant,
                requirement,
                content=str(args.get("message") or ""),
                documents=documents,
            )
        )
    return _session_view(ctx, session)


@tool(
    "get_spec",
    title="Read the spec",
    description="""
The full specification the analyst wrote (Markdown, or the template's YAML),
with its revision, validation issues, assumptions it flagged and open
decisions.""",
    scope=config.SCOPE_READ,
    props={"session_id": SESSION_ID},
    required=("session_id",),
    read_only=True,
)
def get_spec(ctx, args):
    from zango.apps.agent_mode.services.common import in_app

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    with in_app(tenant):
        r = _load_requirement(session)
        return {
            "session_id": str(session.object_uuid),
            "format": r.spec_format,
            "is_draft": bool(r.spec_is_draft),
            "revision": r.draft_revision,
            "version": r.spec_version,
            "spec": r.spec_markdown or "",
            "issues": r.validation_issues or [],
            "flags": r.spec_flags or [],
            "open_decisions": r.open_decisions or [],
        }


@tool(
    "update_spec",
    title="Replace the spec",
    description="""
Replace the whole spec with your edited text (from get_spec). Give the
`revision` you edited so a concurrent change is not overwritten. For small
changes, asking the analyst with answer_questions is usually better.""",
    scope=config.SCOPE_WRITE,
    props={
        "session_id": SESSION_ID,
        "spec": {"type": "string", "description": "The complete spec text."},
        "revision": {
            "type": "integer",
            "description": "The revision get_spec returned.",
        },
    },
    required=("session_id", "spec"),
)
def update_spec(ctx, args):
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.services.requirements import save_spec_text
    from zango.apps.agent_mode.template_spec import save_manual

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    with in_app(tenant):
        r = _load_requirement(session)
        template = r.template if r.template_slug else None
        if template is not None and template.is_yaml:
            revision = args.get("revision")
            _check(
                save_manual(
                    r,
                    str(args.get("spec") or ""),
                    r.draft_revision if revision is None else revision,
                )
            )
        else:
            _check(save_spec_text(r, str(args.get("spec") or "")))
    return _session_view(ctx, session)


@tool(
    "resolve_decisions",
    title="Confirm assumptions and brand",
    description="""
Confirm assumptions the analyst flagged in the spec (`flags` from get_spec,
by path, or "all"), and/or set the app's brand colour (#rrggbb). Open
decisions are answered with answer_questions.""",
    scope=config.SCOPE_WRITE,
    props={
        "session_id": SESSION_ID,
        "confirm_flags": {
            "anyOf": [
                {"type": "array", "items": {"type": "string"}},
                {"type": "string", "enum": ["all"]},
            ],
            "description": 'Flag paths to accept as they are, or "all".',
        },
        "brand_color": {"type": "string", "description": "Brand colour like #4f46e5."},
    },
    required=("session_id",),
)
def resolve_decisions(ctx, args):
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.template_spec import confirm_flags, set_brand

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    with in_app(tenant):
        r = _load_requirement(session)
        if r.is_thinking:
            raise ToolError(
                "The analyst is still working on the spec. Try again shortly."
            )
        flags = args.get("confirm_flags")
        if flags:
            paths = (
                [f.get("path") for f in r.spec_flags or []]
                if flags == "all"
                else list(flags)
            )
            if paths:
                _check(confirm_flags(r, paths))
        if args.get("brand_color"):
            _check(set_brand(r, args["brand_color"]))
        if not flags and not args.get("brand_color"):
            raise ToolError("Give confirm_flags and/or brand_color.")
    return _session_view(ctx, session)


@tool(
    "get_preview",
    title="Get a preview link",
    description="""
A fresh link to the prototype preview (opens in any browser, no login,
expires after a while). For a change, `baseline` links to the app as it is
now, to compare.""",
    scope=config.SCOPE_READ,
    props={
        "session_id": SESSION_ID,
        "baseline": {
            "type": "boolean",
            "description": "The current app instead of the proposed change.",
        },
    },
    required=("session_id",),
    read_only=True,
)
def get_preview(ctx, args):
    from zango.apps.agent_mode.services.common import in_app

    from .preview_links import make_link

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    with in_app(tenant):
        r = _load_requirement(session)
        link = make_link(
            ctx.request,
            app_uuid=tenant.uuid,
            requirement=r,
            baseline=bool(args.get("baseline")),
        )
    if link is None:
        raise ToolError(
            "There is no preview yet. The analyst draws it while writing the spec."
        )
    return link


@tool(
    "discard_session",
    title="Discard a change",
    description="Drop a change request that was never approved. The app keeps its current version.",
    scope=config.SCOPE_WRITE,
    props={"session_id": SESSION_ID},
    required=("session_id",),
    destructive=True,
)
def discard_session(ctx, args):
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.services.requirements import discard

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    with in_app(tenant):
        _check(discard(_load_requirement(session)))
    return _session_view(ctx, session)


# ---------------------------------------------------------------------------
# Build and access
# ---------------------------------------------------------------------------


@tool(
    "approve_and_build",
    title="Approve and build",
    description="""
Approve the spec and start building the app. Call it when next_action is
"approve", or "failed" with can_retry: a build that stopped partway carries
on from where it stopped. Returns at once; then poll get_build_status.""",
    scope=config.SCOPE_APPROVE,
    props={"session_id": SESSION_ID},
    required=("session_id",),
    rate="approve",
)
def approve_and_build(ctx, args):
    from zango.apps.agent_mode.models import RequirementStatus, TriggerKind
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.services.requirements import approve
    from zango.apps.agent_mode.services.runs import start_run

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    with in_app(tenant):
        r = _load_requirement(session)
        if r.status != RequirementStatus.APPROVED:
            _check(
                approve(
                    r,
                    user_label=ctx.caller.label,
                    commit=bool(r.spec_is_draft),
                    base_revision=r.draft_revision,
                )
            )
        # A build of this spec that stopped partway (usage limit, timeout, stop) carries on
        # where it left off instead of starting over and paying for the work twice.
        from zango.apps.agent_mode.services.runs import can_resume, resume_run

        previous = r.runs.order_by("-queued_at").first()
        if can_resume(previous):
            code, payload = resume_run(tenant, previous, user_label=ctx.caller.label)
        else:
            code, payload = start_run(
                tenant,
                requirement_uuid=r.object_uuid,
                data={},
                user_label=ctx.caller.label,
                trigger_kind=TriggerKind.API,
            )
        if code == 409 and payload.get("run_uuid"):
            from zango.apps.agent_mode.models import AgentRun

            running = AgentRun.objects.filter(object_uuid=payload["run_uuid"]).first()
            if running is None or running.requirement_id != r.pk:
                raise ToolError(
                    "Another build is running on this app. Wait for it to finish, then try again.",
                    data={"run_id": payload["run_uuid"]},
                    status=409,
                )
            payload = {"uuid": payload["run_uuid"]}
        elif code not in (200, 201):
            raise from_service(code, payload)
    session.run_uuid = payload["uuid"]
    session.save(update_fields=["run_uuid", "modified_at"])
    return _session_view(ctx, session)


@tool(
    "get_build_status",
    title="Get build status",
    description="""
How the build is going: a plain status line, `progress` (step X of N, minutes
so far, the latest milestones) and next_action ("wait_build" to keep polling,
"user_action" if it paused, "done" with the app's URL, or "failed"). Pass the
last `progress.cursor` as `since` to get only the milestones after it.""",
    scope=config.SCOPE_READ,
    props={
        "session_id": SESSION_ID,
        "since": {
            "type": "integer",
            "description": "progress.cursor from your previous call: only newer milestones.",
        },
    },
    required=("session_id",),
    read_only=True,
)
def get_build_status(ctx, args):
    since = args.get("since")
    try:
        since = int(since) if since is not None else None
    except (TypeError, ValueError):
        raise ToolError("`since` must be the number progress.cursor returned.")
    session = get_session(ctx.caller, args.get("session_id"))
    ctx.session_uuid = str(session.object_uuid)
    if session.app_uuid:
        ctx.app_uuid = str(session.app_uuid)
    return describe(ctx.caller, session, ctx.request, since=since)


def _session_run(session):
    from zango.apps.agent_mode.models import AgentRun

    run = (
        AgentRun.objects.filter(object_uuid=session.run_uuid).first()
        if session.run_uuid
        else None
    )
    if run is None:
        raise ToolError("This session has no build yet.")
    return run


@tool(
    "continue_build",
    title="Continue a paused build",
    description="""
Continue a build that paused for a person (next_action "user_action") once
its pending_actions are done. `skip` finishes without the checks it was
waiting for.""",
    scope=config.SCOPE_APPROVE,
    props={
        "session_id": SESSION_ID,
        "skip": {
            "type": "boolean",
            "description": "Finish without the checks that were waiting.",
        },
    },
    required=("session_id",),
)
def continue_build(ctx, args):
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.services.runs import continue_run

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    with in_app(tenant):
        _check(continue_run(tenant, _session_run(session), skip=bool(args.get("skip"))))
    return _session_view(ctx, session)


@tool(
    "abort_build",
    title="Stop the build",
    description="Stop this session's running build.",
    scope=config.SCOPE_APPROVE,
    props={"session_id": SESSION_ID},
    required=("session_id",),
    destructive=True,
)
def abort_build(ctx, args):
    from zango.apps.agent_mode.services.common import in_app
    from zango.apps.agent_mode.services.runs import abort_run

    session, tenant = _session_requirement(ctx, args.get("session_id"))
    with in_app(tenant):
        _check(abort_run(_session_run(session), user_label=ctx.caller.label))
    return _session_view(ctx, session)


def _finished_run(ctx, app_id):
    from zango.apps.agent_mode.services.common import in_app

    from .handover import latest_finished_run

    tenant = tenant_for(ctx.caller, app_id)
    ctx.app_uuid = str(tenant.uuid)
    with in_app(tenant):
        run = latest_finished_run()
    return tenant, run


@tool(
    "get_app_access",
    title="Get app access",
    description="Where to open a built app, its roles and its test users' sign-in names (no passwords).",
    scope=config.SCOPE_READ,
    props={"app_id": APP_ID},
    required=("app_id",),
    read_only=True,
)
def get_app_access(ctx, args):
    from .handover import access_payload

    tenant, run = _finished_run(ctx, args.get("app_id"))
    return {
        "app": {
            "id": str(tenant.uuid),
            "name": tenant.name,
            **access_payload(tenant, run, ctx.request),
        }
    }


@tool(
    "get_test_credentials",
    title="Get test-user passwords",
    description="""
The test users' sign-in names and the passwords the last build set. Every
call is recorded. Share them only with the person who asked.""",
    scope=config.SCOPE_CREDENTIALS,
    props={"app_id": APP_ID},
    required=("app_id",),
    read_only=True,
    rate="credentials",
)
def get_test_credentials(ctx, args):
    from .handover import credentials_payload

    tenant, run = _finished_run(ctx, args.get("app_id"))
    if run is None:
        raise ToolError("This app has not been built yet.")
    return {
        "app": {
            "id": str(tenant.uuid),
            "name": tenant.name,
            **credentials_payload(tenant, run, ctx.request),
        }
    }


def text_of(payload) -> str:
    return json.dumps(payload, indent=1, ensure_ascii=False, default=str)
