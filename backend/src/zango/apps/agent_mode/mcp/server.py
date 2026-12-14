"""The MCP endpoint: stateless Streamable HTTP with plain JSON replies.

POST /mcp carries one JSON-RPC message and gets one JSON reply; there is no
server-sent event stream (GET answers 405) and no Mcp-Session-Id, because the
backend runs sync gunicorn workers and a held-open stream per caller would tie
one up for a whole build. Long work is followed by polling a status tool.
"""

from __future__ import annotations

import json
import logging
import time

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from . import config
from .auth import authenticate, unauthorized
from .errors import ToolError
from .tools import REGISTRY, Ctx, text_of


log = logging.getLogger(__name__)

PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]

INSTRUCTIONS = """\
Zango Agent Mode builds business apps from a description, the way the Zango
console does: an analyst asks clarifying questions and writes a spec with a
clickable prototype preview; once approved, the app is built and handed over.

Work in a loop on one session:
1. create_app (or start_change for an existing app) returns a session.
2. Read next_action on every result and do what it says:
   wait / wait_build -> call get_session / get_build_status after retry_after_seconds;
   answer_questions -> answer the questions by id, or reply with a message;
   review -> fix what `blocker` says (usually by asking the analyst);
   approve -> show your human the preview link, then approve_and_build;
   user_action -> do pending_actions, then continue_build;
   done -> the app is live: share app.url; get_test_credentials if allowed.
Business decisions belong to your human: ask them rather than guess. If a
result carries `questions`, even while next_action is wait, show them to your
human right away and use their words; never invent questions or answer for them.

A build takes a while (a new app about an hour). In a chat with a person,
share the new progress milestones, check for at most about 3 minutes, then end
your turn: tell them it is building and that they can ask you for an update.
Unattended agents poll every retry_after_seconds and pass progress.cursor back
as `since` so they only report what is new.
"""

RATE_LIMITS = {
    # bucket: (calls, seconds)
    "default": (240, 60),
    "create": (10, 3600),
    "approve": (30, 3600),
    "credentials": (30, 3600),
}


# ---------------------------------------------------------------------------
# JSON-RPC plumbing
# ---------------------------------------------------------------------------


def _result(msg_id, result) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code: int, message: str, data=None) -> dict:
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def _cors(response):
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Headers"] = (
        "Authorization, Content-Type, Accept, mcp-protocol-version, mcp-session-id"
    )
    response["Access-Control-Allow-Methods"] = "POST, GET, OPTIONS"
    response["Access-Control-Expose-Headers"] = "WWW-Authenticate"
    return response


def _rate_limited(caller, bucket: str) -> bool:
    from django.core.cache import cache

    calls, seconds = RATE_LIMITS.get(bucket, RATE_LIMITS["default"])
    window = int(time.time() // seconds)
    key = f"agent_mode_mcp:rate:{caller.user.pk}:{caller.client_id}:{bucket}:{window}"
    try:
        count = cache.get_or_set(key, 0, seconds)
        cache.incr(key)
    except Exception:  # noqa: BLE001 - no cache, no limit
        return False
    return count >= calls


def _audit(caller, ctx, name: str, ok: bool, status: int, message: str = "") -> None:
    from zango.apps.shared.agent_mode.models import McpAuditEntry

    try:
        McpAuditEntry.objects.create(
            user=caller.user,
            client_id=caller.client_id,
            tool=name[:64],
            app_uuid=ctx.app_uuid if ctx else None,
            session_uuid=ctx.session_uuid if ctx else None,
            ok=ok,
            status=status,
            message=(message or "")[:2000],
        )
    except Exception:  # noqa: BLE001 - never fail a call over its audit row
        log.exception("agent_mode mcp: audit write failed")


# ---------------------------------------------------------------------------
# Methods
# ---------------------------------------------------------------------------


def _initialize(params, request, caller):
    asked = (params or {}).get("protocolVersion")
    version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
    return {
        "protocolVersion": version,
        "capabilities": {
            "tools": {"listChanged": False},
            "resources": {"subscribe": False, "listChanged": False},
            "prompts": {"listChanged": False},
        },
        "serverInfo": {
            "name": config.SERVER_NAME,
            "title": "Zango Agent Mode",
            "version": "1.0.0",
        },
        "instructions": INSTRUCTIONS,
    }


def _tools_list(params, request, caller):
    return {"tools": [t.listing() for t in REGISTRY.values()]}


def _tools_call(params, request, caller):
    params = params or {}
    name = params.get("name")
    args = params.get("arguments") or {}
    tool = REGISTRY.get(name)
    if tool is None:
        raise _RpcError(-32602, f"Unknown tool: {name}")
    if not isinstance(args, dict):
        raise _RpcError(-32602, "arguments must be an object")

    ctx = Ctx(caller=caller, request=request)
    if not caller.has(tool.scope):
        message = (
            f"This connection may not use {name}: it needs the '{tool.scope}' permission. "
            "Reconnect and grant it, or ask a person to do this step in the console."
        )
        _audit(caller, ctx, name, False, 403, message)
        return _tool_error(message, {"missing_scope": tool.scope})
    if _rate_limited(caller, "default") or (
        tool.rate != "default" and _rate_limited(caller, tool.rate)
    ):
        message = "Too many requests from this connection. Wait a minute and try again."
        _audit(caller, ctx, name, False, 429, message)
        return _tool_error(message, {"retry_after_seconds": 60})

    try:
        payload = tool.fn(ctx, args)
    except ToolError as exc:
        _audit(caller, ctx, name, False, exc.status, exc.message)
        return _tool_error(exc.message, exc.data)
    except Exception:  # noqa: BLE001
        log.exception("agent_mode mcp: tool %s failed", name)
        _audit(caller, ctx, name, False, 500, "internal error")
        return _tool_error(
            "Something went wrong on the Zango side. Try again; if it keeps failing, use the console."
        )
    _audit(caller, ctx, name, True, 200)
    return {
        "content": [{"type": "text", "text": text_of(payload)}],
        "structuredContent": payload,
        "isError": False,
    }


def _tool_error(message: str, data: dict | None = None) -> dict:
    body = {"error": message, **(data or {})}
    return {
        "content": [{"type": "text", "text": text_of(body)}],
        "structuredContent": body,
        "isError": True,
    }


# -- resources --------------------------------------------------------------

RESOURCE_TEMPLATES = [
    {
        "uriTemplate": "zango://sessions/{session_id}/spec",
        "name": "spec",
        "title": "Session spec",
        "description": "The spec the analyst wrote for a session (Markdown or the template's YAML).",
        "mimeType": "text/plain",
    },
    {
        "uriTemplate": "zango://sessions/{session_id}/prototype.html",
        "name": "prototype",
        "title": "Prototype preview HTML",
        "description": "The prototype preview as one HTML page. Large; prefer the preview link.",
        "mimeType": "text/html",
    },
    {
        "uriTemplate": "zango://sessions/{session_id}/report",
        "name": "report",
        "title": "Build report",
        "description": "The build's HTML report, once a build has run.",
        "mimeType": "text/html",
    },
]


def _resources_list(params, request, caller):
    return {"resources": []}


def _resource_templates(params, request, caller):
    return {"resourceTemplates": RESOURCE_TEMPLATES}


def _resources_read(params, request, caller):
    import re

    from zango.apps.agent_mode.services.common import in_app

    from .session import get_session

    uri = str((params or {}).get("uri") or "")
    m = re.fullmatch(
        r"zango://sessions/([0-9a-fA-F-]{36})/(spec|prototype\.html|report)", uri
    )
    if not m:
        raise _RpcError(-32002, f"Resource not found: {uri}")
    if not caller.has(config.SCOPE_READ):
        raise _RpcError(-32002, "This connection may not read Agent Mode resources.")
    try:
        session = get_session(caller, m.group(1))
    except ToolError as exc:
        raise _RpcError(-32002, exc.message)
    if not session.requirement_uuid:
        raise _RpcError(-32002, "The app is still being created.")

    from zango.apps.agent_mode.models import AgentRequirement, AgentRun
    from zango.apps.shared.tenancy.models import TenantModel

    tenant = TenantModel.objects.filter(uuid=session.app_uuid).first()
    if tenant is None:
        raise _RpcError(-32002, "The app no longer exists.")
    kind = m.group(2)
    with in_app(tenant):
        req = AgentRequirement.objects.filter(
            object_uuid=session.requirement_uuid
        ).first()
        if req is None:
            raise _RpcError(-32002, "The requirement no longer exists.")
        if kind == "spec":
            text, mime = req.spec_markdown or "", "text/plain"
        elif kind == "prototype.html":
            from zango.apps.agent_mode.services.prototypes import render_prototype

            code, page = render_prototype(req)
            if code != 200:
                raise _RpcError(-32002, page.get("message", "No prototype yet."))
            text, mime = page.html(), "text/html"
        else:
            from zango.api.platform.agent_mode.v1.views import _report_file

            run = (
                AgentRun.objects.filter(object_uuid=session.run_uuid).first()
                if session.run_uuid
                else None
            )
            target = _report_file(run) if run else None
            if target is None:
                raise _RpcError(-32002, "This session has no build report yet.")
            text, mime = (
                target.read_text(encoding="utf-8", errors="replace"),
                "text/html",
            )
    return {"contents": [{"uri": uri, "mimeType": mime, "text": text}]}


# -- prompts ----------------------------------------------------------------

PROMPT = {
    "name": "build_zango_app",
    "title": "Build an app with Zango",
    "description": "Guide for building (or changing) an app through Agent Mode, start to finish.",
    "arguments": [
        {"name": "idea", "description": "What the app should do.", "required": True},
        {
            "name": "app_id",
            "description": "An existing app to change instead.",
            "required": False,
        },
    ],
}


def _prompts_list(params, request, caller):
    return {"prompts": [PROMPT]}


def _prompts_get(params, request, caller):
    params = params or {}
    if params.get("name") != PROMPT["name"]:
        raise _RpcError(-32602, f"Unknown prompt: {params.get('name')}")
    args = params.get("arguments") or {}
    idea = str(args.get("idea") or "").strip()
    start = (
        f"Call start_change with app_id {args['app_id']} and this change: {idea}"
        if args.get("app_id")
        else f"Call create_app with this description: {idea}"
    )
    text = (
        INSTRUCTIONS
        + "\n"
        + start
        + "\nKeep me updated in plain words: show me the analyst's questions you can't answer "
        "yourself, and the preview link before approving."
    )
    return {
        "description": PROMPT["description"],
        "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
    }


METHODS = {
    "initialize": _initialize,
    "ping": lambda p, r, c: {},
    "tools/list": _tools_list,
    "tools/call": _tools_call,
    "resources/list": _resources_list,
    "resources/templates/list": _resource_templates,
    "resources/read": _resources_read,
    "prompts/list": _prompts_list,
    "prompts/get": _prompts_get,
}


class _RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def handle(message, request, caller):
    """One JSON-RPC message → reply dict, or None for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid Request")
    method = message.get("method")
    msg_id = message.get("id")
    is_notification = "id" not in message
    if method is None:
        return None  # a response from the client to something we never sent
    if is_notification:
        return None  # notifications/initialized, notifications/cancelled, …
    fn = METHODS.get(method)
    if fn is None:
        return _error(msg_id, -32601, f"Method not found: {method}")
    try:
        return _result(msg_id, fn(message.get("params"), request, caller))
    except _RpcError as exc:
        return _error(msg_id, exc.code, exc.message)
    except Exception:  # noqa: BLE001
        log.exception("agent_mode mcp: %s failed", method)
        return _error(msg_id, -32603, "Internal error")


@csrf_exempt
def mcp_endpoint(request, *args, **kwargs):
    if request.method == "OPTIONS":
        return _cors(HttpResponse(status=204))
    if request.method == "DELETE":
        return _cors(HttpResponse(status=405))  # stateless: no session to end
    if request.method != "POST":
        response = HttpResponse(status=405)
        response["Allow"] = "POST, OPTIONS"
        return _cors(response)

    caller = authenticate(request)
    if caller is None:
        has_header = bool(request.headers.get("Authorization"))
        return _cors(unauthorized(request, error="invalid_token" if has_header else ""))

    try:
        message = json.loads(request.body or b"null")
    except ValueError:
        return _cors(JsonResponse(_error(None, -32700, "Parse error"), status=400))

    if isinstance(message, list):  # a batch (protocol 2025-03-26 allowed them)
        replies = [
            r for r in (handle(m, request, caller) for m in message) if r is not None
        ]
        if not replies:
            return _cors(HttpResponse(status=202))
        return _cors(JsonResponse(replies, safe=False))

    reply = handle(message, request, caller)
    if reply is None:
        return _cors(HttpResponse(status=202))
    return _cors(JsonResponse(reply))
