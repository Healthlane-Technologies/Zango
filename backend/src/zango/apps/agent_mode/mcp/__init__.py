"""Agent Mode over MCP.

An MCP endpoint inside zango core that lets another agent (Claude, a Slack
bot, an orchestrator) run the same app-building flow the console runs:
describe the app, answer the analyst's questions, review the spec and the
prototype preview, approve, build, and hand over access.

Zango is its own OAuth 2.1 authorization server (django-oauth-toolkit); the
access tokens it issues are accepted only here.

Plan: AGENT_MODE_MCP_PLAN.html. Progress: AGENT_MODE_MCP_PROGRESS.md.
"""
