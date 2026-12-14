"""Platform API views for Agent Mode.

Mounted under /api/v1/apps/<app_uuid>/agent-mode/.

Mirrors the code_execution API: `set_app_schema_path` binds the tenant from
the URL, responses go through `get_api_response`, and the event tail uses the
same `after_seq` / `is_terminal` contract the panel already knows how to poll.
"""

from __future__ import annotations

import logging

from rest_framework.parsers import FormParser, JSONParser, MultiPartParser

from django.db import connection
from django.utils.decorators import method_decorator

from zango.apps.agent_mode.models import (
    ACTIVE_STATUSES,
    RUN_PHASE_ORDER,
    TERMINAL_STATUSES,
    AgentRequirement,
    AgentRequirementDocument,
    AgentRun,
    AgentRunEvent,
    TriggerKind,
)
from zango.core.api import (
    TenantMixin,
    ZangoGenericPlatformAPIView,
    get_api_response,
)
from zango.core.api.utils import ZangoAPIPagination
from zango.core.common_utils import set_app_schema_path

from .serializers import (
    AgentRequirementDetailSerializer,
    AgentRequirementListSerializer,
    AgentRunDetailSerializer,
    AgentRunListSerializer,
)


log = logging.getLogger(__name__)

# The workflow itself lives in zango.apps.agent_mode.services, shared with the
# MCP tools; these views bind the app, read the request and answer.
from zango.apps.agent_mode.services import requirements as req_service  # noqa: E402
from zango.apps.agent_mode.services import runs as run_service  # noqa: E402
from zango.apps.agent_mode.services.common import user_label_of  # noqa: E402


def _answer(code, payload):
    return get_api_response(code in (200, 201), payload, code)


def _bind_tenant(view, app_uuid):
    tenant = view.get_tenant(app_uuid=app_uuid)
    connection.set_tenant(tenant)
    return tenant


def _iso(value):
    """datetime -> ISO string.

    `get_api_response` does a bare `json.dumps()`, so a raw datetime in a
    hand-built payload raises "Object of type datetime is not JSON
    serializable". DRF serializers cover the other endpoints; this one
    assembles its response manually.
    """
    return value.isoformat() if value is not None else None


def _user_label(request) -> str:
    return user_label_of(getattr(request, "user", None))


@method_decorator(set_app_schema_path, name="dispatch")
class AgentModeAvailabilityView(ZangoGenericPlatformAPIView, TenantMixin):
    """GET availability/ — drives whether the App Settings CTA renders."""

    def get(self, request, app_uuid, *args, **kwargs):
        from zango.apps.agent_mode.availability import probe

        try:
            tenant = _bind_tenant(self, app_uuid)
            payload = probe(tenant)
            in_flight = (
                AgentRun.objects.exclude(status__in=list(TERMINAL_STATUSES))
                .order_by("-queued_at")
                .first()
            )
            payload["in_flight_run"] = (
                {
                    "uuid": str(in_flight.object_uuid),
                    "status": in_flight.status,
                    "started_at": _iso(in_flight.started_at),
                }
                if in_flight
                else None
            )
            from django.conf import settings as dj

            payload["open_prototype"] = bool(
                getattr(dj, "AGENT_MODE_OPEN_PROTOTYPE", True)
            )
            last = AgentRun.objects.order_by("-queued_at").first()
            payload["last_run"] = (
                {
                    "uuid": str(last.object_uuid),
                    "status": last.status,
                    "ended_at": _iso(last.ended_at),
                    "requires_restart": last.requires_restart,
                }
                if last
                else None
            )
            return get_api_response(True, payload, 200)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: availability probe failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRunListCreateView(
    ZangoGenericPlatformAPIView, TenantMixin, ZangoAPIPagination
):
    """GET runs/ — history.  POST runs/ — start a run."""

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get(self, request, app_uuid, *args, **kwargs):
        try:
            _bind_tenant(self, app_uuid)
            for stopping in AgentRun.objects.filter(
                abort_requested=True, status__in=list(ACTIVE_STATUSES)
            ):
                _close_if_abandoned(stopping)
            qs = AgentRun.objects.all()
            status_filter = request.GET.get("status")
            if status_filter:
                qs = qs.filter(status=status_filter)
            search = request.GET.get("search")
            if search:
                qs = qs.filter(prompt__icontains=search)
            paginated = self.paginate_queryset(qs, request, view=self)
            serializer = AgentRunListSerializer(paginated, many=True)
            return get_api_response(
                True,
                {"runs": self.get_paginated_response_data(serializer.data)},
                200,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: run list failed")
            return get_api_response(False, {"message": str(exc)}, 500)

    def post(self, request, app_uuid, *args, **kwargs):
        try:
            tenant = _bind_tenant(self, app_uuid)
            return _answer(
                *run_service.start_run(
                    tenant,
                    requirement_uuid=request.data.get("requirement_uuid"),
                    data=dict(request.data),
                    user_label=_user_label(request),
                    trigger_kind=TriggerKind.UI,
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: run create failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRunDetailView(ZangoGenericPlatformAPIView, TenantMixin):
    """GET runs/{uuid}/"""

    def get(self, request, app_uuid, run_uuid, *args, **kwargs):
        try:
            tenant = _bind_tenant(self, app_uuid)
            try:
                run = AgentRun.objects.get(object_uuid=run_uuid)
            except AgentRun.DoesNotExist:
                return get_api_response(False, {"message": "run not found"}, 404)
            _close_if_abandoned(run)
            data = AgentRunDetailSerializer(run).data
            if data.get("report") and _report_file(run) is not None:
                data["report"]["html_url"] = (
                    f"/api/v1/apps/{app_uuid}/agent-mode/runs/{run.object_uuid}/report.html"
                )
            if run.requires_restart:
                from django.conf import settings as dj

                if getattr(dj, "AGENT_MODE_RESTART_SIGNAL_FILE", ""):
                    data["restart_hint"] = (
                        "Model, task or settings files changed. The app worker "
                        "was signalled to restart and load the new code."
                    )
                else:
                    data["restart_hint"] = (
                        "Model, task or settings files changed. Restart the app "
                        "server and any Celery workers to load the new code."
                    )
            # Where to actually open the app. Paired with the test users, this
            # is the whole hand-off: credentials are useless without a link.
            try:
                from zango.apps.agent_mode.context import app_access

                data["app_access"] = app_access(tenant, request=request)
            except Exception:  # noqa: BLE001 - never fail the detail response
                log.exception("agent_mode: could not resolve the app URL")
                data["app_access"] = {"domain": "", "url": "", "path": "/"}
            return get_api_response(True, data, 200)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: run detail failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRunEventTailView(ZangoGenericPlatformAPIView, TenantMixin):
    """GET runs/{uuid}/event-tail/

    Forward tail: ?after_seq=N -> events with seq > N, ascending.
    Backward page: ?before_seq=N&limit=M -> the latest M with seq < N, also
    ascending so the client can prepend.

    `is_terminal` tells the client when to stop polling.
    """

    DEFAULT_PAGE_SIZE = 100
    MAX_PAGE_SIZE = 500
    FIELDS = (
        "seq",
        "ts",
        "kind",
        "phase",
        "level",
        "message",
        "tool_name",
        "tool_use_id",
        "parent_tool_use_id",
        "is_error",
        "data",
    )

    def get(self, request, app_uuid, run_uuid, *args, **kwargs):
        try:
            _bind_tenant(self, app_uuid)
            try:
                run = AgentRun.objects.only(
                    "id", "status", "total_cost_usd", "num_turns"
                ).get(object_uuid=run_uuid)
            except AgentRun.DoesNotExist:
                return get_api_response(False, {"message": "run not found"}, 404)

            try:
                limit = min(
                    self.MAX_PAGE_SIZE,
                    max(1, int(request.GET.get("limit", self.DEFAULT_PAGE_SIZE))),
                )
            except (TypeError, ValueError):
                limit = self.DEFAULT_PAGE_SIZE

            base = AgentRunEvent.objects.filter(run_id=run.id)
            total = base.count()
            before_raw = request.GET.get("before_seq")

            if before_raw is not None:
                try:
                    before_seq = int(before_raw)
                except (TypeError, ValueError):
                    before_seq = 0
                events = list(
                    base.filter(seq__lt=before_seq)
                    .order_by("-seq")
                    .values(*self.FIELDS)[:limit]
                )
                events.reverse()
            else:
                try:
                    after_seq = int(request.GET.get("after_seq", 0))
                except (TypeError, ValueError):
                    after_seq = 0
                events = list(
                    base.filter(seq__gt=after_seq)
                    .order_by("seq")
                    .values(*self.FIELDS)[:limit]
                )

            for row in events:
                ts = row.get("ts")
                row["ts"] = ts.isoformat() if ts else None

            oldest = events[0]["seq"] if events else None
            newest = events[-1]["seq"] if events else None
            is_terminal = run.status in TERMINAL_STATUSES

            return get_api_response(
                True,
                {
                    "status": run.status,
                    "is_terminal": is_terminal,
                    # Coarse stage for the progress timeline. Derived from the
                    # newest event so it survives page reloads mid-run.
                    "phase": (
                        "done"
                        if is_terminal
                        else (
                            AgentRunEvent.objects.filter(run_id=run.id)
                            .order_by("-seq")
                            .values_list("phase", flat=True)
                            .first()
                            or "preparing"
                        )
                    ),
                    "phase_order": list(RUN_PHASE_ORDER),
                    "events": events,
                    # Alias so the existing log-tail client shape also works.
                    "lines": events,
                    "oldest_seq": oldest,
                    "newest_seq": newest,
                    "total": total,
                    "has_more_before": bool(oldest and oldest > 1),
                    "next_seq": newest,
                    "progress": {
                        "turns": run.num_turns,
                        "cost_usd": str(run.total_cost_usd)
                        if run.total_cost_usd is not None
                        else None,
                    },
                },
                200,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: event tail failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRunAbortView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST runs/{uuid}/abort/ — cooperative first, revoke as a fallback."""

    def post(self, request, app_uuid, run_uuid, *args, **kwargs):
        try:
            _bind_tenant(self, app_uuid)
            try:
                run = AgentRun.objects.get(object_uuid=run_uuid)
            except AgentRun.DoesNotExist:
                return get_api_response(False, {"message": "run not found"}, 404)

            return _answer(*run_service.abort_run(run, user_label=_user_label(request)))
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: abort failed")
            return get_api_response(False, {"message": str(exc)}, 500)


_close_if_abandoned = run_service.close_if_abandoned


def _report_file(run):
    """The run's HTML build report, if it exists inside its workspace's .zas/; else None."""
    from pathlib import Path

    raw = ((run.studio_report or {}).get("report") or {}).get("html_path") or ""
    if not raw or not run.workspace_path:
        return None
    try:
        zas = (Path(run.workspace_path) / ".zas").resolve()
        target = Path(raw).resolve()
    except OSError:
        return None
    if zas not in target.parents or not target.is_file():
        return None
    return target


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRunReportView(ZangoGenericPlatformAPIView, TenantMixin):
    """GET runs/{uuid}/report.html — the build skill's HTML report.

    Generated by the build skill from test output, so it is served the way an
    untrusted page is: sandboxed (opaque origin, scripts only) and never
    sniffed.
    """

    def get(self, request, app_uuid, run_uuid, *args, **kwargs):
        from django.http import HttpResponse

        try:
            _bind_tenant(self, app_uuid)
            try:
                run = AgentRun.objects.get(object_uuid=run_uuid)
            except AgentRun.DoesNotExist:
                return get_api_response(False, {"message": "run not found"}, 404)
            target = _report_file(run)
            if target is None:
                return get_api_response(
                    False, {"message": "This run has no build report."}, 404
                )
            response = HttpResponse(
                target.read_text(encoding="utf-8", errors="replace"),
                content_type="text/html; charset=utf-8",
            )
            response["Content-Security-Policy"] = "sandbox allow-scripts"
            response["X-Content-Type-Options"] = "nosniff"
            response["Cache-Control"] = "private, no-store"
            return response
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: report failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRunContinueView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST runs/{uuid}/continue/ — go on with a build that paused for the user.

    ``{"skip": false}`` re-checks what the build was waiting for and, when it
    is done, continues from the checkpoint; if it is not, the run stays
    waiting and the response says what is still missing. ``{"skip": true}``
    finishes without the checks that were waiting (recorded as skipped by the
    user).
    """

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request, app_uuid, run_uuid, *args, **kwargs):
        try:
            tenant = _bind_tenant(self, app_uuid)
            try:
                run = AgentRun.objects.get(object_uuid=run_uuid)
            except AgentRun.DoesNotExist:
                return get_api_response(False, {"message": "run not found"}, 404)
            skip = str(request.data.get("skip", "")).lower() in ("true", "1")
            return _answer(*run_service.continue_run(tenant, run, skip=skip))
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: continue failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRunResumeView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST runs/{uuid}/resume/ — continue an interrupted run.

    A build that stops partway — exhausted API credits, a tripped budget, a
    timeout, an aborted run — leaves real work on disk. Starting over throws
    it away and pays for it twice. Resuming reuses the SDK session, so the
    agent continues with its own context rather than rediscovering the
    workspace.

    Forks the session rather than continuing it in place, so the failed run's
    transcript stays intact and a resume can itself be resumed.
    """

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    # A successful run has nothing to continue.
    RESUMABLE = run_service.RESUMABLE

    def post(self, request, app_uuid, run_uuid, *args, **kwargs):
        try:
            tenant = _bind_tenant(self, app_uuid)
            try:
                previous = AgentRun.objects.get(object_uuid=run_uuid)
            except AgentRun.DoesNotExist:
                return get_api_response(False, {"message": "run not found"}, 404)
            return _answer(
                *run_service.resume_run(
                    tenant, previous, user_label=_user_label(request)
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: resume failed")
            return get_api_response(False, {"message": str(exc)}, 500)


# ---------------------------------------------------------------------------
# Phase 1 — requirement gathering
# ---------------------------------------------------------------------------


_dispatch_turn = req_service.dispatch_turn
_append_user_message = req_service.append_user_message


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementListCreateView(
    ZangoGenericPlatformAPIView, TenantMixin, ZangoAPIPagination
):
    """GET requirements/ — history.  POST requirements/ — start gathering."""

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get(self, request, app_uuid, *args, **kwargs):
        try:
            _bind_tenant(self, app_uuid)
            qs = AgentRequirement.objects.all()
            status_filter = request.GET.get("status")
            if status_filter:
                qs = qs.filter(status=status_filter)
            paginated = self.paginate_queryset(qs, request, view=self)
            data = AgentRequirementListSerializer(paginated, many=True).data
            return get_api_response(
                True, {"requirements": self.get_paginated_response_data(data)}, 200
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: requirement list failed")
            return get_api_response(False, {"message": str(exc)}, 500)

    def post(self, request, app_uuid, *args, **kwargs):
        from zango.apps.agent_mode.documents import DocumentError, read_uploads
        from zango.apps.agent_mode.preview_focus import clean_focus

        try:
            tenant = _bind_tenant(self, app_uuid)
            try:
                documents = read_uploads(request)
            except DocumentError as exc:
                return get_api_response(False, {"message": str(exc)}, 400)
            # What the user pointed at in the preview starts the change.
            return _answer(
                *req_service.create_requirement(
                    tenant,
                    prompt=request.data.get("prompt") or "",
                    documents=documents,
                    reference=request.data.get("reference") or "",
                    preview_mode=request.data.get("preview_mode"),
                    focus=clean_focus(request.data.get("focus")),
                    user_label=_user_label(request),
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: requirement create failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementDetailView(ZangoGenericPlatformAPIView, TenantMixin):
    """GET requirements/{uuid}/ — the conversation, spec and status."""

    def get(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        from django.db.models import Prefetch

        try:
            _bind_tenant(self, app_uuid)
            try:
                # attachments without their bytes: one query, not one per message
                requirement = AgentRequirement.objects.prefetch_related(
                    Prefetch(
                        "messages__attachments",
                        queryset=AgentRequirementDocument.objects.only(
                            "pk", "name", "content_type", "size", "message_id"
                        ).order_by("pk"),
                    )
                ).get(object_uuid=requirement_uuid)
            except AgentRequirement.DoesNotExist:
                return get_api_response(False, {"message": "not found"}, 404)
            return get_api_response(
                True, AgentRequirementDetailSerializer(requirement).data, 200
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: requirement detail failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementMessageView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST requirements/{uuid}/messages/ — reply and get another turn."""

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        try:
            tenant = _bind_tenant(self, app_uuid)
            try:
                requirement = AgentRequirement.objects.get(object_uuid=requirement_uuid)
            except AgentRequirement.DoesNotExist:
                return get_api_response(False, {"message": "not found"}, 404)

            from zango.apps.agent_mode.documents import DocumentError, read_uploads
            from zango.apps.agent_mode.preview_focus import clean_focus

            # Files attached in the chat: reference material for this turn.
            try:
                documents = read_uploads(request)
            except DocumentError as exc:
                return get_api_response(False, {"message": str(exc)}, 400)
            return _answer(
                *req_service.post_message(
                    tenant,
                    requirement,
                    content=request.data.get("content") or "",
                    answers=request.data.get("answers"),
                    documents=documents,
                    focus=clean_focus(request.data.get("focus")),
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: requirement message failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementSpecView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST requirements/{uuid}/spec/ — the user edits the spec directly.

    Faster than another agent turn for a small correction, and every revision
    is versioned so nothing is lost.
    """

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        """GET requirements/{uuid}/spec/ — the spec, its checks and what changed."""
        from zango.apps.agent_mode.template_spec import spec_payload

        try:
            _bind_tenant(self, app_uuid)
            try:
                requirement = AgentRequirement.objects.get(object_uuid=requirement_uuid)
            except AgentRequirement.DoesNotExist:
                return get_api_response(False, {"message": "not found"}, 404)
            return get_api_response(True, spec_payload(requirement), 200)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: spec read failed")
            return get_api_response(False, {"message": str(exc)}, 500)

    def _manual(self, app_uuid, requirement_uuid, action):
        try:
            _bind_tenant(self, app_uuid)
            try:
                requirement = AgentRequirement.objects.get(object_uuid=requirement_uuid)
            except AgentRequirement.DoesNotExist:
                return get_api_response(False, {"message": "not found"}, 404)
            code, payload = action(requirement)
            return get_api_response(code == 200, payload, code)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: spec edit failed")
            return get_api_response(False, {"message": str(exc)}, 500)

    def put(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        """PUT requirements/{uuid}/spec/ — {yaml, base_revision}: save the whole YAML."""
        from zango.apps.agent_mode.template_spec import save_manual

        return self._manual(
            app_uuid,
            requirement_uuid,
            lambda r: save_manual(
                r, request.data.get("yaml"), request.data.get("base_revision")
            ),
        )

    def patch(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        """PATCH requirements/{uuid}/spec/ — {ops, base_revision}: apply path edits."""
        from zango.apps.agent_mode.template_spec import patch_manual

        return self._manual(
            app_uuid,
            requirement_uuid,
            lambda r: patch_manual(
                r, request.data.get("ops"), request.data.get("base_revision")
            ),
        )

    def post(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        try:
            _bind_tenant(self, app_uuid)
            try:
                requirement = AgentRequirement.objects.get(object_uuid=requirement_uuid)
            except AgentRequirement.DoesNotExist:
                return get_api_response(False, {"message": "not found"}, 404)
            return _answer(
                *req_service.save_spec_text(
                    requirement, request.data.get("spec_markdown") or ""
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: spec edit failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementThemeView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST requirements/{uuid}/theme/ — {primary}: the preview's colour picker sets the brand
    colour (app.theme.primary) without an agent turn."""

    def post(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        from zango.apps.agent_mode.template_spec import set_brand

        try:
            _bind_tenant(self, app_uuid)
            try:
                requirement = AgentRequirement.objects.get(object_uuid=requirement_uuid)
            except AgentRequirement.DoesNotExist:
                return get_api_response(False, {"message": "not found"}, 404)
            code, payload = set_brand(requirement, request.data.get("primary"))
            return get_api_response(code == 200, payload, code)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: brand colour save failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementSpecValidateView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST requirements/{uuid}/spec/validate/ — check YAML without saving it.

    Body ``{yaml?}``; without it, the stored spec is checked. Never calls the
    agent, so the panel can call it as the user types.
    """

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        from zango.apps.shared.app_templates.services.spec.validate import validate_text

        try:
            _bind_tenant(self, app_uuid)
            try:
                requirement = AgentRequirement.objects.get(object_uuid=requirement_uuid)
            except AgentRequirement.DoesNotExist:
                return get_api_response(False, {"message": "not found"}, 404)
            template = requirement.template if requirement.template_slug else None
            if template is None or not template.is_yaml:
                return get_api_response(True, {"issues": []}, 200)
            text = request.data.get("yaml")
            if text is None:
                text = requirement.spec_markdown
            strict = str(request.data.get("strict", "")).lower() in ("1", "true")
            _, issues = validate_text(str(text), template, strict=strict)
            return get_api_response(True, {"issues": issues}, 200)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: spec validate failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementSpecFinalizeView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST requirements/{uuid}/spec/finalize/ — {base_revision}: mark the spec ready."""

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        from zango.apps.agent_mode.template_spec import finalize

        try:
            _bind_tenant(self, app_uuid)
            try:
                requirement = AgentRequirement.objects.get(object_uuid=requirement_uuid)
            except AgentRequirement.DoesNotExist:
                return get_api_response(False, {"message": "not found"}, 404)
            code, payload = finalize(requirement, request.data.get("base_revision"))
            return get_api_response(code == 200, payload, code)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: spec finalize failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementDocumentsView(ZangoGenericPlatformAPIView, TenantMixin):
    """GET requirements/{uuid}/documents/ — what the user gave the analyst."""

    def get(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        from zango.apps.agent_mode.documents import document_list

        try:
            _bind_tenant(self, app_uuid)
            requirement = AgentRequirement.objects.filter(
                object_uuid=requirement_uuid
            ).first()
            if requirement is None:
                return get_api_response(False, {"message": "not found"}, 404)
            rows = requirement.documents.all().defer("data", "extracted_text")
            return get_api_response(True, {"documents": document_list(rows)}, 200)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: document list failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementDocumentFileView(ZangoGenericPlatformAPIView, TenantMixin):
    """GET requirements/{uuid}/documents/{id}/ — the original file, as a download."""

    def get(self, request, app_uuid, requirement_uuid, doc_id, *args, **kwargs):
        from django.http import HttpResponse

        try:
            _bind_tenant(self, app_uuid)
            doc = AgentRequirementDocument.objects.filter(
                requirement__object_uuid=requirement_uuid, pk=doc_id
            ).first()
            if doc is None:
                return get_api_response(False, {"message": "not found"}, 404)
            response = HttpResponse(bytes(doc.data), content_type=doc.content_type)
            # A download, so an uploaded file never renders as a page. Raster images
            # (magic bytes checked at upload; no SVG) may be shown inline as chat thumbnails.
            inline = request.GET.get("inline") == "1" and doc.content_type in (
                "image/png",
                "image/jpeg",
                "image/gif",
                "image/webp",
            )
            response["Content-Disposition"] = (
                f'{"inline" if inline else "attachment"}; filename="{doc.name}"'
            )
            response["X-Content-Type-Options"] = "nosniff"
            if inline:
                response["Content-Security-Policy"] = "default-src 'none'; sandbox"
            return response
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: document download failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementPrototypeView(ZangoGenericPlatformAPIView, TenantMixin):
    """GET requirements/{uuid}/prototype/[?v=N]: the open prototype as one HTML page.

    The console shows it in a sandboxed frame (no same-origin); the CSP is in the page
    and repeated here, so a direct open is as locked down as the frame.
    """

    def get(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        from django.http import HttpResponse

        from zango.apps.agent_mode.services.prototypes import (
            prototype_headers,
            render_prototype,
        )

        try:
            _bind_tenant(self, app_uuid)
            req = AgentRequirement.objects.filter(object_uuid=requirement_uuid).first()
            if req is None:
                return get_api_response(False, {"message": "not found"}, 404)
            code, page = render_prototype(
                req,
                version=request.GET.get("v"),
                baseline=bool(request.GET.get("baseline")),
            )
            if code != 200:
                return get_api_response(False, page, code)
            if request.headers.get("If-None-Match") == page.etag:
                return HttpResponse(status=304)
            response = HttpResponse(
                page.html(), content_type="text/html; charset=utf-8"
            )
            prototype_headers(response, page.etag)
            return response
        except (TypeError, ValueError):
            return get_api_response(False, {"message": "bad version"}, 400)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: prototype failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementFlagsConfirmView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST requirements/{uuid}/flags/confirm/ — {paths}: the user accepts these assumptions."""

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        from zango.apps.agent_mode.template_spec import confirm_flags

        try:
            _bind_tenant(self, app_uuid)
            requirement = AgentRequirement.objects.filter(
                object_uuid=requirement_uuid
            ).first()
            if requirement is None:
                return get_api_response(False, {"message": "not found"}, 404)
            if requirement.is_thinking:
                return get_api_response(
                    False, {"message": "The agent is still working on this spec."}, 409
                )
            code, payload = confirm_flags(requirement, request.data.get("paths"))
            return get_api_response(code == 200, payload, code)
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: flag confirm failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementDiscardView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST requirements/{uuid}/discard/ — drop a change that was never approved.

    The app keeps its current version: a change edits a copy of it, so nothing is lost.
    """

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        try:
            _bind_tenant(self, app_uuid)
            requirement = AgentRequirement.objects.filter(
                object_uuid=requirement_uuid
            ).first()
            if requirement is None:
                return get_api_response(False, {"message": "not found"}, 404)
            return _answer(*req_service.discard(requirement))
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: discard failed")
            return get_api_response(False, {"message": str(exc)}, 500)


@method_decorator(set_app_schema_path, name="dispatch")
class AgentRequirementApproveView(ZangoGenericPlatformAPIView, TenantMixin):
    """POST requirements/{uuid}/approve/ — lock the spec and enable building."""

    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request, app_uuid, requirement_uuid, *args, **kwargs):
        try:
            _bind_tenant(self, app_uuid)
            try:
                requirement = AgentRequirement.objects.get(object_uuid=requirement_uuid)
            except AgentRequirement.DoesNotExist:
                return get_api_response(False, {"message": "not found"}, 404)

            # "Commit for build": a template draft the user is happy with is
            # finalized and approved in one step.
            return _answer(
                *req_service.approve(
                    requirement,
                    user_label=_user_label(request),
                    commit=str(request.data.get("commit", "")).lower() in ("true", "1"),
                    base_revision=request.data.get("base_revision"),
                )
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("agent_mode: approve failed")
            return get_api_response(False, {"message": str(exc)}, 500)
