from django.urls import path

from .mcp_views import (
    McpApiKeyDetailView,
    McpApiKeyRotateView,
    McpApiKeysView,
    McpActivityView,
    McpClientDetailView,
    McpClientsView,
    McpConnectionDetailView,
    McpConnectionsView,
    McpStatusView,
)
from .views import (
    AgentAppScaffoldCreateView,
    AgentAppScaffoldDetailView,
    AgentAppScaffoldRequirementView,
    AgentModeAvailabilityPlatformView,
    AgentModeSettingsValidateView,
    AgentModeSettingsView,
)


urlpatterns = [
    path("settings/", AgentModeSettingsView.as_view()),
    path("settings/validate/", AgentModeSettingsValidateView.as_view()),
    path("availability/", AgentModeAvailabilityPlatformView.as_view()),
    # Build with Agent — describe it, and the agent names and launches the app.
    path("scaffolds/", AgentAppScaffoldCreateView.as_view()),
    path("scaffolds/<uuid:scaffold_uuid>/", AgentAppScaffoldDetailView.as_view()),
    path(
        "scaffolds/<uuid:scaffold_uuid>/requirement/",
        AgentAppScaffoldRequirementView.as_view(),
    ),
    # Agent Mode over MCP: connected clients and what they did.
    path("mcp/status/", McpStatusView.as_view()),
    path("mcp/connections/", McpConnectionsView.as_view()),
    path("mcp/connections/<str:client_id>/", McpConnectionDetailView.as_view()),
    path("mcp/clients/", McpClientsView.as_view()),
    path("mcp/clients/<str:client_id>/", McpClientDetailView.as_view()),
    path("mcp/api-keys/", McpApiKeysView.as_view()),
    path("mcp/api-keys/<uuid:key_id>/", McpApiKeyDetailView.as_view()),
    path("mcp/api-keys/<uuid:key_id>/rotate/", McpApiKeyRotateView.as_view()),
    path("mcp/activity/", McpActivityView.as_view()),
]
