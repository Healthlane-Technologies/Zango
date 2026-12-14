"""Agent Mode over MCP: the pieces that need no running app.

JSON-RPC handling, scope checks, client registration rules, preview link
signing, answer composition and the session's next_action. The end-to-end flow
is exercised against a live server (AGENT_MODE_MCP_PROGRESS.md, "Test").
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest import mock

from django.core import signing
from django.test import RequestFactory, SimpleTestCase, override_settings

from zango.apps.agent_mode.mcp import config, server
from zango.apps.agent_mode.mcp.auth import McpCaller
from zango.apps.agent_mode.mcp.errors import ToolError, from_service
from zango.apps.agent_mode.mcp.oauth import redirect_uri_problem
from zango.apps.agent_mode.mcp.tools import REGISTRY, _compose_answers


def caller(*scopes):
    return McpCaller(
        user=SimpleNamespace(pk=1, email="a@b.c", platform_user=SimpleNamespace(is_superadmin=True)),
        client_id="cid",
        client_name="Claude",
        scopes=set(scopes),
    )


def rpc(method, params=None, msg_id=1):
    return {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}


class JsonRpcTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().post("/mcp")
        audit = mock.patch.object(server, "_audit")
        rate = mock.patch.object(server, "_rate_limited", return_value=False)
        self.audit = audit.start()
        rate.start()
        self.addCleanup(audit.stop)
        self.addCleanup(rate.stop)

    def test_initialize_echoes_a_known_version_and_lists_capabilities(self):
        reply = server.handle(rpc("initialize", {"protocolVersion": "2025-06-18"}), self.request, caller())
        self.assertEqual(reply["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", reply["result"]["capabilities"])
        self.assertIn("next_action", reply["result"]["instructions"])

    def test_initialize_answers_an_unknown_version_with_ours(self):
        reply = server.handle(rpc("initialize", {"protocolVersion": "1999-01-01"}), self.request, caller())
        self.assertEqual(reply["result"]["protocolVersion"], server.PROTOCOL_VERSIONS[0])

    def test_notifications_get_no_reply(self):
        self.assertIsNone(
            server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, self.request, caller())
        )

    def test_unknown_method_and_tool(self):
        self.assertEqual(server.handle(rpc("nope"), self.request, caller())["error"]["code"], -32601)
        reply = server.handle(rpc("tools/call", {"name": "nope"}), self.request, caller())
        self.assertEqual(reply["error"]["code"], -32602)

    def test_every_tool_is_listed_with_a_schema_and_a_known_scope(self):
        tools = server.handle(rpc("tools/list"), self.request, caller())["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, set(REGISTRY))
        for t in REGISTRY.values():
            self.assertIn(t.scope, config.ALL_SCOPES, t.name)
            self.assertEqual(t.input_schema["type"], "object")
            for name in t.input_schema["required"]:
                self.assertIn(name, t.input_schema["properties"], t.name)

    def test_a_tool_without_its_scope_is_refused_as_a_tool_error_and_audited(self):
        reply = server.handle(
            rpc("tools/call", {"name": "approve_and_build", "arguments": {"session_id": "x"}}),
            self.request,
            caller(config.SCOPE_READ),
        )
        result = reply["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["missing_scope"], config.SCOPE_APPROVE)
        self.assertEqual(self.audit.call_args.args[3:5], (False, 403))

    def test_a_tool_error_comes_back_readable(self):
        with mock.patch.dict(REGISTRY["list_apps"].__dict__, {"fn": mock.Mock(side_effect=ToolError("No app."))}):
            reply = server.handle(rpc("tools/call", {"name": "list_apps"}), self.request, caller(config.SCOPE_READ))
        self.assertTrue(reply["result"]["isError"])
        self.assertEqual(reply["result"]["structuredContent"]["error"], "No app.")

    def test_a_crash_is_not_leaked(self):
        boom = mock.Mock(side_effect=RuntimeError("secret detail"))
        with mock.patch.dict(REGISTRY["list_apps"].__dict__, {"fn": boom}):
            reply = server.handle(rpc("tools/call", {"name": "list_apps"}), self.request, caller(config.SCOPE_READ))
        self.assertTrue(reply["result"]["isError"])
        self.assertNotIn("secret detail", json.dumps(reply))

    def test_success_carries_text_and_structured_content(self):
        with mock.patch.dict(REGISTRY["list_apps"].__dict__, {"fn": mock.Mock(return_value={"apps": []})}):
            reply = server.handle(rpc("tools/call", {"name": "list_apps"}), self.request, caller(config.SCOPE_READ))
        result = reply["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"], {"apps": []})
        self.assertEqual(json.loads(result["content"][0]["text"]), {"apps": []})

    def test_prompt_names_the_start_tool(self):
        reply = server.handle(
            rpc("prompts/get", {"name": "build_zango_app", "arguments": {"idea": "leave tracker"}}),
            self.request,
            caller(),
        )
        self.assertIn("create_app", reply["result"]["messages"][0]["content"]["text"])


@override_settings(AGENT_MODE_MCP_ENABLED=True, AGENT_MODE_MCP_PUBLIC=True, AGENT_MODE_MCP_BASE_URL="")
class EndpointTests(SimpleTestCase):
    def test_no_token_gets_401_pointing_at_the_resource_metadata(self):
        request = RequestFactory().post("/mcp", data="{}", content_type="application/json")
        response = server.mcp_endpoint(request)
        self.assertEqual(response.status_code, 401)
        self.assertIn(
            'resource_metadata="http://testserver/.well-known/oauth-protected-resource"',
            response["WWW-Authenticate"],
        )

    def test_get_is_not_a_stream(self):
        self.assertEqual(server.mcp_endpoint(RequestFactory().get("/mcp")).status_code, 405)

    def test_switched_off_routes_are_404(self):
        from django.http import Http404

        gated = config.mcp_route(lambda request: "ok")
        with override_settings(AGENT_MODE_MCP_ENABLED=False):
            with self.assertRaises(Http404):
                gated(RequestFactory().get("/mcp"))
        self.assertEqual(gated(RequestFactory().get("/mcp")), "ok")

    def test_metadata_points_at_this_server(self):
        from zango.apps.agent_mode.mcp.oauth import (
            authorization_server_metadata,
            protected_resource_metadata,
        )

        a = json.loads(authorization_server_metadata(RequestFactory().get("/")).content)
        self.assertEqual(a["registration_endpoint"], "http://testserver/oauth/register/")
        self.assertEqual(a["code_challenge_methods_supported"], ["S256"])
        r = json.loads(protected_resource_metadata(RequestFactory().get("/")).content)
        self.assertEqual(r["resource"], "http://testserver/mcp")
        self.assertEqual(r["authorization_servers"], ["http://testserver"])


@override_settings(AGENT_MODE_MCP_REDIRECT_HOSTS=["claude.ai"])
class RedirectUriTests(SimpleTestCase):
    def test_loopback_and_claude_are_allowed(self):
        for uri in (
            "http://localhost:53682/callback",
            "http://127.0.0.1:9000/cb",
            "https://claude.ai/api/mcp/auth_callback",
        ):
            self.assertIsNone(redirect_uri_problem(uri), uri)

    def test_other_hosts_plain_http_and_fragments_are_refused(self):
        for uri in (
            "https://evil.example.com/cb",
            "http://claude.ai/api/mcp/auth_callback",
            "https://claude.ai.evil.com/cb",
            "http://localhost/cb#frag",
            "javascript:alert(1)",
        ):
            self.assertIsNotNone(redirect_uri_problem(uri), uri)


class AnswersTests(SimpleTestCase):
    QUESTIONS = [
        {"id": "q1", "question": "Who approves a visit?", "type": "single", "options": ["Manager", "Nobody"]},
        {"id": "q2", "question": "Proof needed?", "type": "multi", "options": ["Photo", "GPS"]},
    ]

    def test_answers_read_like_the_console_sends_them(self):
        text = _compose_answers(self.QUESTIONS, {"q1": "Manager", "q2": ["Photo", "GPS"]})
        self.assertEqual(text, "Who approves a visit?\n→ Manager\n\nProof needed?\n→ Photo, GPS")

    def test_unknown_ids_are_refused_with_the_known_ones(self):
        with self.assertRaises(ToolError) as ctx:
            _compose_answers(self.QUESTIONS, {"q9": "x"})
        self.assertEqual(ctx.exception.data["question_ids"], ["q1", "q2"])


class PreviewLinkTests(SimpleTestCase):
    @override_settings(AGENT_MODE_MCP_BASE_URL="https://studio.example.com")
    def test_link_is_signed_and_pinned_to_the_prototype(self):
        from zango.apps.agent_mode.mcp.preview_links import SALT, make_link

        req = SimpleNamespace(object_uuid="r-1", prototype_parts={"a": "b"}, prototype_hash="h1", prototype_revision=3)
        link = make_link(RequestFactory().get("/"), app_uuid="app-1", requirement=req)
        self.assertTrue(link["url"].startswith("https://studio.example.com/mcp/preview/"))
        token = link["url"].rstrip("/").rsplit("/", 1)[1]
        self.assertEqual(signing.loads(token, salt=SALT), {"a": "app-1", "r": "r-1", "h": "h1", "b": 0})
        self.assertEqual(link["revision"], 3)

    def test_no_prototype_no_link(self):
        from zango.apps.agent_mode.mcp.preview_links import make_link

        req = SimpleNamespace(object_uuid="r", prototype_parts={}, prototype_hash="", prototype_revision=0)
        self.assertIsNone(make_link(RequestFactory().get("/"), app_uuid="a", requirement=req))

    @override_settings(AGENT_MODE_MCP_PREVIEW_SECONDS=1)
    def test_an_expired_link_says_so(self):
        from zango.apps.agent_mode.mcp.preview_links import SALT, preview_view

        token = signing.dumps({"a": "x", "r": "y", "h": "", "b": 0}, salt=SALT)
        with mock.patch("django.core.signing.time.time", return_value=__import__("time").time() + 60):
            response = preview_view(RequestFactory().get("/"), token)
        self.assertEqual(response.status_code, 410)

    def test_a_forged_link_is_404(self):
        from zango.apps.agent_mode.mcp.preview_links import preview_view

        self.assertEqual(preview_view(RequestFactory().get("/"), "not-a-token").status_code, 404)


class ServiceErrorTests(SimpleTestCase):
    def test_a_refused_service_call_keeps_its_details(self):
        err = from_service(409, {"message": "A run is already in progress.", "run_uuid": "u"})
        self.assertEqual((err.message, err.data, err.status), ("A run is already in progress.", {"run_uuid": "u"}, 409))


class ReadyToBuildTests(SimpleTestCase):
    def test_approve_needs_the_scope_else_a_person_approves(self):
        from zango.apps.agent_mode.mcp.session import _ready_to_build

        out = {"message": "", "next_action": ""}
        _ready_to_build(out, caller(config.SCOPE_APPROVE))
        self.assertEqual(out["next_action"], "approve")
        out = {"message": "Spec done.", "next_action": ""}
        _ready_to_build(out, caller(config.SCOPE_READ))
        self.assertEqual(out["next_action"], "human_approval")
        self.assertIn("console", out["message"])

    def test_a_finished_draft_counts_as_approvable(self):
        from zango.apps.agent_mode.mcp import session

        draft = SimpleNamespace(spec_is_draft=True)
        with mock.patch(
            "zango.apps.agent_mode.template_spec.approval_problem",
            return_value=(409, {"message": "The spec is still a draft. Finish the interview, or save it yourself, first."}),
        ):
            self.assertEqual(session._approvable(draft), (True, None))
        with mock.patch(
            "zango.apps.agent_mode.template_spec.approval_problem",
            return_value=(409, {"message": "Answer the open decisions on the Review tab before approving."}),
        ):
            ok, blocker = session._approvable(draft)
        self.assertFalse(ok)
        self.assertIn("open decisions", blocker["message"])


class FinishedRunTests(SimpleTestCase):
    """A finished build is "done" only when people can use the app (the console's card)."""

    def state(self, status, card_state, session_id="s1"):
        from zango.apps.agent_mode.mcp import session

        run = SimpleNamespace(
            object_uuid="r1", status=status, started_at=None, ended_at=None,
            studio_report={"user_status": {"state": card_state, "headline": "H", "body": "B"}},
            pending_actions=[], refresh_from_db=lambda: None,
            is_terminal=True, session_id=session_id,
        )
        out = {"app": {"id": "a", "name": "n"}}
        with mock.patch("zango.apps.agent_mode.services.runs.close_if_abandoned"), \
                mock.patch("zango.apps.agent_mode.services.runs.current_phase", return_value="done"), \
                mock.patch("zango.apps.agent_mode.mcp.handover.access_payload", return_value={"url": "u"}):
            session._run_state(out, run, None, None, caller())
        return out

    def test_core_step_failing_is_not_done_and_resumes(self):
        out = self.state("partial", "building")
        self.assertEqual(out["next_action"], "failed")
        self.assertTrue(out["can_retry"])
        self.assertIn("another round of fixes", out["message"])

    def test_only_polish_left_is_done(self):
        out = self.state("partial", "finishing")
        self.assertEqual((out["next_action"], out["app"]["url"]), ("done", "u"))

    def test_ready_is_done(self):
        self.assertEqual(self.state("success", "ready")["next_action"], "done")


class PublicAppDomainTests(SimpleTestCase):
    """An app reached through a dev tunnel: MCP hands out the tunnel name."""

    def _tenant(self, *domains):
        qs = mock.Mock()
        qs.order_by.return_value.values_list.return_value = list(domains)
        return SimpleNamespace(domains=qs)

    def test_tunnel_name_is_preferred(self):
        from zango.apps.agent_mode.mcp import handover

        tenant = self._tenant("abc-def.trycloudflare.com", "rapid-bluff.zango.com")
        with mock.patch(
            "zango.apps.agent_mode.context.app_access",
            return_value={"url": "http://rapid-bluff.zango.com:8000/app/", "path": "/app/"},
        ):
            self.assertEqual(
                handover.app_url(tenant, None), "https://abc-def.trycloudflare.com/app/"
            )

    def test_own_domain_without_a_tunnel(self):
        from zango.apps.agent_mode.mcp import handover

        tenant = self._tenant("rapid-bluff.zango.com")
        with mock.patch(
            "zango.apps.agent_mode.context.app_access",
            return_value={"url": "http://rapid-bluff.zango.com:8000/app/", "path": "/app/"},
        ):
            self.assertEqual(
                handover.app_url(tenant, None), "http://rapid-bluff.zango.com:8000/app/"
            )

    @override_settings(AGENT_MODE_MCP_APP_DOMAIN_SUFFIXES=[])
    def test_no_suffixes_means_no_public_name(self):
        from zango.apps.agent_mode.mcp import handover

        self.assertEqual(
            handover.public_domain(self._tenant("abc-def.trycloudflare.com")), ""
        )


class BuildProgressTests(SimpleTestCase):
    """Progress while building: plain milestones, never failures; `since` gives only new ones."""

    def _run(self, events, phases, started=True):
        from datetime import datetime, timedelta, timezone as tz

        from zango.apps.agent_mode.mcp import progress as progress_mod

        t0 = datetime(2026, 12, 14, 6, 0, tzinfo=tz.utc)
        phase_rows = [
            {"phase": ph, "seq": seq, "at": t0 + timedelta(minutes=seq)} for ph, seq in phases
        ]
        event_rows = [(seq, t0 + timedelta(minutes=seq), msg) for seq, msg in events]

        objects = mock.Mock()

        def _filter(**kw):
            qs = mock.Mock()
            if "kind__in" in kw:
                qs.exclude.return_value.order_by.return_value.values_list.return_value = event_rows
            else:
                qs.values.return_value.annotate.return_value = phase_rows
            return qs

        objects.filter.side_effect = _filter
        patcher = mock.patch(
            "zango.apps.agent_mode.models.AgentRunEvent.objects", objects
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return SimpleNamespace(id=1, started_at=t0 if started else None), progress_mod

    EVENTS = [
        (2, "Starting Agent Mode in /some/workspace"),
        (5, "Running studio:ws_migrate …"),
        (6, "Platform issue reported: ui.flow.x.create.employee: it broke"),
        (7, "Running studio:test:ui …"),
        (9, "Checking a build slice: pages.requests, entities.leave_request, kit."),
        (11, "Running studio:test:ui …"),
    ]

    def test_milestones_are_plain_and_leave_failures_out(self):
        run, mod = self._run(self.EVENTS, [("preparing", 1), ("building", 3)])
        labels = [m["label"] for m in mod.milestones(run)]
        self.assertEqual(
            labels,
            [
                "Build started",
                "Writing the app's code",
                "Setting up the database",
                "Trying the app in a browser",
                "Checking the requests page, leave request records and the look and feel",
            ],
        )
        self.assertFalse(any("issue" in l.lower() or "fail" in l.lower() for l in labels))

    def test_since_returns_only_newer_milestones(self):
        run, mod = self._run(self.EVENTS, [("building", 3)])
        p = mod.progress(run, kind="new_app", since=5)
        self.assertEqual(
            [m["label"] for m in p["milestones"]],
            [
                "Trying the app in a browser",
                "Checking the requests page, leave request records and the look and feel",
            ],
        )
        self.assertEqual(p["cursor"], 9)
        self.assertEqual((p["step"], p["of"]), (4, 5))

    def test_queued_build_says_so(self):
        run, mod = self._run([], [], started=False)
        p = mod.progress(run, kind="change")
        self.assertEqual(mod.status_line(p), "The build is queued and will start shortly.")
        self.assertEqual(p["typical_minutes"], 25)


class PollingGuidanceTests(SimpleTestCase):
    def test_instructions_tell_chat_clients_to_hand_back(self):
        self.assertIn("at most about 3 minutes", server.INSTRUCTIONS)
        self.assertIn("progress.cursor", server.INSTRUCTIONS)

    def test_build_status_accepts_since(self):
        self.assertIn("since", REGISTRY["get_build_status"].listing()["inputSchema"]["properties"])


class ApiKeyTests(SimpleTestCase):
    """Static keys for bots: lookup, the app allowlist per mode, and the auth path."""

    def _key(self, **kw):
        import uuid
        from datetime import timedelta

        from django.utils import timezone

        base = dict(
            object_uuid=uuid.uuid4(),
            name="Slack bot",
            scopes="apps:read apps:create",
            app_mode="own",
            app_uuids=[],
            expires_at=None,
            is_revoked=False,
            user=SimpleNamespace(
                is_active=True,
                email="svc@x.y",
                platform_user=SimpleNamespace(is_active=True, is_superadmin=False),
            ),
        )
        base.update(kw)
        key = SimpleNamespace(**base)
        key.client_id = f"apikey_{key.object_uuid.hex}"
        return key

    def test_only_zk_tokens_are_treated_as_keys(self):
        from zango.apps.agent_mode.mcp import apikeys

        self.assertTrue(apikeys.looks_like_key("zk_abc"))
        self.assertFalse(apikeys.looks_like_key("eyJhbGciOi"))

    def test_hash_is_stable_and_not_the_key(self):
        from zango.apps.agent_mode.mcp import apikeys

        self.assertEqual(apikeys.hash_key("zk_a"), apikeys.hash_key("zk_a"))
        self.assertNotIn("zk_a", apikeys.hash_key("zk_a"))

    def test_allowlist_per_mode(self):
        from zango.apps.agent_mode.mcp import apikeys

        # own: an explicit empty list (not None, which would mean "everything")
        self.assertEqual(apikeys.allowed_apps_for(self._key(app_mode="own")), [])
        self.assertEqual(
            apikeys.allowed_apps_for(self._key(app_mode="selected", app_uuids=["a", "b"])),
            ["a", "b"],
        )
        self.assertIsNone(apikeys.allowed_apps_for(self._key(app_mode="all")))

    def test_valid_key_becomes_a_caller_with_its_scopes_and_client_id(self):
        from zango.apps.agent_mode.mcp import auth

        key = self._key()
        request = RequestFactory().post("/mcp", HTTP_AUTHORIZATION="Bearer zk_secret")
        with mock.patch.object(auth.apikeys, "find_key", return_value=key), mock.patch.object(
            auth.apikeys, "touch"
        ):
            who = auth.authenticate(request)
        self.assertEqual(who.client_id, key.client_id)
        self.assertTrue(who.is_api_key)
        self.assertEqual(who.scopes, {"apps:read", "apps:create"})
        self.assertEqual(who.allowed_apps, [])

    def test_unknown_revoked_or_expired_key_is_not_a_caller(self):
        from zango.apps.agent_mode.mcp import auth

        request = RequestFactory().post("/mcp", HTTP_AUTHORIZATION="Bearer zk_nope")
        with mock.patch.object(auth.apikeys, "find_key", return_value=None):
            self.assertIsNone(auth.authenticate(request))

    def test_inactive_service_user_is_not_a_caller(self):
        from zango.apps.agent_mode.mcp import auth

        key = self._key()
        key.user.is_active = False
        request = RequestFactory().post("/mcp", HTTP_AUTHORIZATION="Bearer zk_x")
        with mock.patch.object(auth.apikeys, "find_key", return_value=key):
            self.assertIsNone(auth.authenticate(request))

    def test_oauth_caller_is_not_an_api_key(self):
        self.assertFalse(caller().is_api_key)


class CreatorAccessTests(SimpleTestCase):
    """A new app is added to its creator's member record (not for super admins)."""

    def _scaffold(self, platform_user):
        user = SimpleNamespace(pk=7, platform_user=platform_user)
        return SimpleNamespace(created_by_user=user if platform_user is not False else None)

    def test_regular_member_gets_the_app(self):
        from zango.apps.agent_mode.scaffold import _give_creator_access

        apps = mock.Mock()
        member = SimpleNamespace(is_superadmin=False, apps=apps)
        app = SimpleNamespace(name="leave")
        _give_creator_access(self._scaffold(member), app)
        apps.add.assert_called_once_with(app)

    def test_super_admin_is_left_alone(self):
        from zango.apps.agent_mode.scaffold import _give_creator_access

        apps = mock.Mock()
        _give_creator_access(
            self._scaffold(SimpleNamespace(is_superadmin=True, apps=apps)), SimpleNamespace(name="x")
        )
        apps.add.assert_not_called()

    def test_no_creator_is_fine_and_a_failure_does_not_raise(self):
        from zango.apps.agent_mode.scaffold import _give_creator_access

        _give_creator_access(SimpleNamespace(created_by_user=None), SimpleNamespace(name="x"))
        apps = mock.Mock()
        apps.add.side_effect = RuntimeError("db down")
        _give_creator_access(
            self._scaffold(SimpleNamespace(is_superadmin=False, apps=apps)), SimpleNamespace(name="x")
        )


class StalePreviewTests(SimpleTestCase):
    def test_banner_goes_inside_the_body(self):
        from zango.apps.agent_mode.mcp.preview_links import STALE_BANNER, _with_banner

        out = _with_banner("<html><body class='x'><p>hi</p></body></html>")
        self.assertIn("<body class='x'>" + STALE_BANNER, out)
        self.assertTrue(out.endswith("<p>hi</p></body></html>"))

    def test_banner_without_a_body_tag_goes_first(self):
        from zango.apps.agent_mode.mcp.preview_links import STALE_BANNER, _with_banner

        self.assertTrue(_with_banner("<p>hi</p>").startswith(STALE_BANNER))


class PendingQuestionsTests(SimpleTestCase):
    """Questions the analyst posted must show even while it is still working."""

    def _requirement(self, last):
        messages = mock.Mock()
        messages.order_by.return_value.first.return_value = last
        return SimpleNamespace(messages=messages)

    def test_unanswered_questions_are_returned(self):
        from zango.apps.agent_mode.mcp.session import _unanswered_questions

        last = SimpleNamespace(role="assistant", is_question=True, questions=[{"id": "q1"}])
        self.assertEqual(_unanswered_questions(self._requirement(last)), [{"id": "q1"}])

    def test_answered_or_plain_replies_return_nothing(self):
        from zango.apps.agent_mode.mcp.session import _unanswered_questions

        user_last = SimpleNamespace(role="user", is_question=False, questions=[])
        prose = SimpleNamespace(role="assistant", is_question=False, questions=[])
        self.assertEqual(_unanswered_questions(self._requirement(user_last)), [])
        self.assertEqual(_unanswered_questions(self._requirement(prose)), [])
        self.assertEqual(_unanswered_questions(self._requirement(None)), [])
