"""Agent Mode workflow services.

The console's REST views and the MCP tools both call these, so the two front
doors behave the same. Every function returns ``(http_status, payload)`` the
way the REST views always answered; a view wraps that in ``get_api_response``,
an MCP tool turns it into a tool result.

Functions that touch TENANT_APPS tables expect the caller to have bound the
app's schema already (``connection.set_tenant`` or :func:`common.in_app`).
"""
