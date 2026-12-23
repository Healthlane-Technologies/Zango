import os
from django_tenants.utils import schema_context
from zango.test.cases import ZangoAppBaseTestCase
from django.test import override_settings
from django.db import connection
from zango.apps.dynamic_models.workspace.base import Workspace
from zango.apps.appauth.models import AppUserModel, UserRoleModel
from zango.test.client import ZangoClient
from django.http import HttpResponseRedirect


@override_settings(ROOT_URLCONF="src.test_project.test_project.url_tenants")
class ZangoAppLoginTest(ZangoAppBaseTestCase):
    initialize_workspace = True

    @classmethod
    def get_test_module_path(self):
        return os.path.join(
            "apps/appauth/test_app_login"
        )
    
    @classmethod
    def sync_policies(self):
        with connection.cursor() as c:
            ws = Workspace(connection.tenant, as_systemuser=True)
            ws.ready()
            ws.sync_policies()

    @classmethod
    def create_app_user(self):
        with schema_context(self.tenant.schema_name):
            UserRoleModel.objects.create(name="app_login_user")
            UserRoleModel.objects.create(name="different_view_user")
            app_user_role = UserRoleModel.objects.filter(name="app_login_user").first()
            role_ids = [app_user_role.id]
            result = AppUserModel.create_user(
                name="John Doe",
                email="test_login_user@gmail.com",
                mobile="0000000000",
                password="#Testpass123",
                role_ids=role_ids,
                require_verification=False,
                force_password_reset=False,
            )
            if not result["success"]:
                raise Exception(result["message"])
            return result["app_user"]

    def test_app_login(self):
        app_user = self.create_app_user()
        self.sync_policies()
        self.client = ZangoClient(self.tenant)
        self.client.user = app_user
        session = self.client.session
        
        session["role_id"] = app_user.roles.filter(name="app_login_user").values_list("id", flat=True)[0]
        session.save()
        
        logged_in = self.client.login(username="test_login_user@gmail.com", password="#Testpass123")
        
        if not logged_in:
            raise Exception("Unable to login user.")
        
        res = self.client.get("/login_app/customer/")
        self.assertEqual(res.status_code, 200)

        self.client.logout()
        # View forbidden after logout
        res = self.client.get("/login_app/customer/")
        self.assertIsInstance(res, HttpResponseRedirect)
        self.assertEqual(res.url, "/login/")

    def test_logged_in_user_policy_map(self):
        app_user = self.create_app_user()
        self.sync_policies()
        self.client = ZangoClient(self.tenant)
        self.client.user = app_user

        # add app_login_user role to app user.
        session = self.client.session
        session["role_id"] = app_user.roles.filter(name="app_login_user").values_list("id", flat=True)[0]
        session.save()

        # login app user.
        logged_in = self.client.login(username="test_login_user@gmail.com", password="#Testpass123")
        
        if not logged_in:
            raise Exception("Unable to login user.")
        
        # app user does not have permission as different_view_user role is not assigned to app user.
        res = self.client.get("/login_app/dummy/")
        self.assertEqual(res.status_code, 403)

        # app_login_user has permission app_login_user is assigned to user.
        res = self.client.get("/login_app/customer/")
        self.assertEqual(res.status_code, 200)

        # assign app_login_user role and different_view_user role to user.
        new_role_ids = UserRoleModel.objects.filter(name__in=["app_login_user", "different_view_user"]).values_list("id", flat=True)
        app_user.add_roles(new_role_ids)

        # set role_id as per the view permissions.
        session = self.client.session
        session["role_id"] = app_user.roles.filter(name="different_view_user").values_list("id", flat=True)[0]  
        session.save()

        # now user has permission to this view.
        res = self.client.get("/login_app/dummy/")
        self.assertEqual(res.status_code, 200)

    def test_switch_role_rejects_unassigned_role(self):
        app_user = self.create_app_user()
        self.sync_policies()
        self.client = ZangoClient(self.tenant)
        self.client.user = app_user

        app_login_role_id = app_user.roles.filter(
            name="app_login_user"
        ).values_list("id", flat=True)[0]
        unassigned_role_id = UserRoleModel.objects.filter(
            name="different_view_user"
        ).values_list("id", flat=True)[0]

        session = self.client.session
        session["role_id"] = app_login_role_id
        session.save()

        logged_in = self.client.login(
            username="test_login_user@gmail.com", password="#Testpass123"
        )
        if not logged_in:
            raise Exception("Unable to login user.")

        # Attempting to switch to a role the user does not hold is rejected.
        res = self.client.post(
            f"/api/v1/appauth/role/switch/?role={unassigned_role_id}"
        )
        self.assertEqual(res.status_code, 403)

        # The session role is unchanged and the gated view stays forbidden.
        self.assertEqual(self.client.session["role_id"], app_login_role_id)
        res = self.client.get("/login_app/dummy/")
        self.assertEqual(res.status_code, 403)

        # Switching to a role the user does hold still succeeds.
        res = self.client.post(
            f"/api/v1/appauth/role/switch/?role={app_login_role_id}"
        )
        self.assertEqual(res.status_code, 200)
        res = self.client.get("/login_app/customer/")
        self.assertEqual(res.status_code, 200)

    def test_access_log_records_role_from_session(self):
        """
        Auth v2 (/api/v1/appauth/...) stores the chosen role in session["role_id"]
        before the user is logged in. The access log must record that role.
        """
        from importlib import import_module

        from django.conf import settings
        from django.contrib.auth import login
        from django.contrib.auth.models import AnonymousUser
        from django.test import RequestFactory

        from zango.apps.accesslogs.models import AppAccessLog

        app_user = self.create_app_user()
        # set_tenant (not schema_context) so connection.tenant is the real app
        # tenant, as it is during a real request.
        connection.set_tenant(self.tenant)
        role_id = app_user.roles.get(name="app_login_user").id

        # The request as Auth v2 leaves it just before Django's login():
        # anonymous user, role already chosen and stored in the session.
        request = RequestFactory().post("/api/v1/appauth/login/")
        request.session = import_module(settings.SESSION_ENGINE).SessionStore()
        request.session["role_id"] = role_id
        request.user = AnonymousUser()
        request.tenant = self.tenant
        login(request, app_user, backend="zango.apps.appauth.auth_backend.AppUserModelBackend")

        log = (
            AppAccessLog.objects.filter(user=app_user, attempt_type="login", is_login_successful=True)
            .order_by("-id")
            .first()
        )
        self.assertIsNotNone(log)
        self.assertEqual(log.role_id, role_id)

    def test_access_log_role_filter_has_no_blank_option(self):
        from zango.api.platform.accesslogs.v1.views import AccessLogViewAPIV1
        from zango.apps.accesslogs.models import AppAccessLog

        app_user = self.create_app_user()
        with schema_context(self.tenant.schema_name):
            role = UserRoleModel.objects.get(name="app_login_user")
            AppAccessLog.objects.create(username="a@x.com", attempt_type="login", is_login_successful=True, user=app_user, role=role)
            AppAccessLog.objects.create(username="b@x.com", attempt_type="login", is_login_successful=True, user=app_user, role=None)
            options = AccessLogViewAPIV1().get_dropdown_options()["role"]
        self.assertEqual([o["label"] for o in options], ["app_login_user"])

    # The Auth v2 login API rate-limits through Django's cache, which is Redis in
    # settings; CI has no Redis, so use an in-memory cache for this test.
    @override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
    def test_role_switch_is_logged(self):
        import json

        from zango.apps.accesslogs.models import AppAccessLog
        from zango.middleware.request import _request_local

        # An earlier test can leave its request in Zango's thread-local store,
        # pointing at a role that no longer exists.
        _request_local.__dict__.clear()

        app_user = self.create_app_user()
        connection.set_tenant(self.tenant)
        other_role = UserRoleModel.objects.get(name="different_view_user")
        login_role_id = UserRoleModel.objects.get(name="app_login_user").id
        app_user.add_roles([login_role_id, other_role.id])  # add_roles replaces the roles

        client = ZangoClient(self.tenant)
        res = client.post(
            "/api/v1/appauth/login/",
            data=json.dumps({"email": "test_login_user@gmail.com", "password": "#Testpass123"}),
            content_type="application/json",
        )
        res = client.post(
            f"/api/v1/appauth/role/set/?role={login_role_id}",
            data="{}",
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)

        res = client.post(f"/api/v1/appauth/role/switch/?role={other_role.id}")
        self.assertEqual(res.status_code, 200)

        connection.set_tenant(self.tenant)
        log = AppAccessLog.objects.filter(user=app_user, attempt_type="switch_role").order_by("-id").first()
        self.assertIsNotNone(log)
        self.assertEqual(log.role_id, other_role.id)
        self.assertTrue(log.is_login_successful)

        # A role switch is not a new session: the user still has one active session.
        self.assertEqual(len(app_user.get_active_sessions()["sessions"]), 1)
