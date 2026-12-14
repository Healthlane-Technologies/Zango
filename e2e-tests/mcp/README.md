# Agent Mode over MCP — end-to-end checks

Run against a local platform with `AGENT_MODE_MCP_ENABLED=True`, a Celery worker on the
`celery,agent_mode` queues, and the zango venv (it has `requests` and `mcp`).

1. `python oauth_flow.py http://localhost:8000 <platform email> <password>`
   Walks the flow Claude uses: 401 → discovery → self-registration → platform login → consent →
   PKCE code → token → refresh rotation, then lists tools, apps, templates and prompts with the
   official MCP client. Writes `token.txt` (git-ignored).
2. `python build_flow.py http://localhost:8000 > build.log`
   Creates an app ("Leave Desk") and follows `next_action` to a live app, answering the analyst
   with its pre-selected options and the recommended decisions. Takes as long as a console build.

To try it by hand from Claude Code instead: `claude mcp add --transport http zango http://localhost:8000/mcp`.
