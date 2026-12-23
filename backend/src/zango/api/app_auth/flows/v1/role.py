import json

from allauth.account.stages import LoginStageController, RoleSelectionStage
from allauth.headless.base import response
from allauth.headless.base.views import APIView

from django.core.exceptions import ValidationError
from django.http import HttpResponse

from zango.apps.accesslogs.signals import record_role_switch
from zango.core.api import ZangoGenericAppAPIView, get_api_response


def _error_response(message, status=400):
    resp = {
        "status": status,
        "errors": [
            {
                "message": message,
            }
        ],
    }
    return HttpResponse(json.dumps(resp), status=status)


def get_assigned_active_role(user, role_id):
    """Return the active role assigned to the user for the given id, else None."""
    if user is None or not role_id:
        return None
    try:
        return user.roles.filter(id=role_id, is_active=True).first()
    except (ValueError, TypeError, ValidationError):
        return None


class UserRoleViewAPIV1(APIView):
    stage_class = RoleSelectionStage

    def handle(self, request, *args, **kwargs):
        self.stage = LoginStageController.enter(request, self.stage_class.key)
        if not self.stage:
            return response.UnauthorizedResponse(request)
        return super().handle(request, *args, **kwargs)

    def respond_stage_error(self):
        return response.UnauthorizedResponse(self.request)

    def respond_next_stage(self):
        self.stage.exit()
        return response.AuthenticationResponse(self.request)

    def post(self, request, *args, **kwargs):
        role_id = request.GET.get("role")
        if role_id is None:
            return _error_response("user role not specified", status=400)
        user = self.stage.login.user
        role = get_assigned_active_role(user, role_id)
        if role is None:
            return _error_response(
                "user is not assigned the specified role", status=403
            )
        request.session["role_id"] = role.id
        response = self.respond_next_stage()
        return get_api_response(
            success=True,
            response_content=json.loads(response.content.decode("utf-8")),
            status=response.status_code,
        )


class SwitchRoleAPIV1(ZangoGenericAppAPIView):
    def post(self, request, *args, **kwargs):
        role_id = request.GET.get("role")
        if role_id is None:
            return _error_response("user role not specified", status=400)
        role = get_assigned_active_role(request.user, role_id)
        if role is None:
            return _error_response(
                "user is not assigned the specified role", status=403
            )
        request.session["role_id"] = role.id
        record_role_switch(request, request.user, role)
        return get_api_response(
            success=True,
            response_content={"message": "switched role"},
            status=200,
        )
