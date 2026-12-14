# Agent Mode MCP — implementation progress

Plan: `AGENT_MODE_MCP_PLAN.html` (OAuth only). Branch: `feat/agent-mode-mcp` (from `feat/ai-agents-console-p0`).
Any MCP client (Claude, a Slack bot, other internal agents) runs the console's Agent Mode flow over MCP:
describe → the analyst's questions → spec + preview → approve and build → app link + test users.

## Status

| Phase | What | Status |
|---|---|---|
| P0 | Service layer (`apps/agent_mode/services/`), REST views call it | done |
| P1 | OAuth server (django-oauth-toolkit), MCP endpoint, read-only tools | done |
| P2 | Full new-app flow tools, signed preview links | done |
| P3 | Templates, documents, change requests, resources, prompt | done |
| P4 | Client registration: Claude (self-registers), Slack bot (management command) | done; Slack bot itself not built |
| P5 | Console: Settings → Connected agents (connections, clients, activity) | done |
| Test | OAuth + MCP e2e; full builds over MCP from a script and from claude.ai | done |
| Extra | Build progress milestones, polling guidance, dev tunnels, consent page redesign, passwords on by default | done |

## Set up on a new machine (e.g. the Mac mini)

Everything runs on that machine: Postgres, Redis, the Zango platform, a Celery worker, and the tunnels that
make it reachable from claude.ai. Nothing secret is in git: copy the project's `.env` across directly.

1. **Code**: clone `Healthlane-Technologies/zelthy3`, `git checkout feat/agent-mode-mcp`.
2. **Python 3.10 venv**, then from `backend/`: `pip install -e .` (pulls `requirements/base.txt`, which now
   includes `django-oauth-toolkit==3.0.1`).
3. **Services**: Postgres and Redis running (`brew install postgresql@14 redis`, start both).
4. **Project**: create a Zango project (`zango start-project …`) or copy `Zelthy3_projects/local_dev_project`.
   Copy `Zelthy3_projects/.env` from this Mac by hand (AirDrop / scp — it holds DB passwords, OIDC secrets,
   `FIELD_ENCRYPTION_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`; never commit it). Adjust `POSTGRES_*` / `REDIS_*`.
   The MCP-specific lines:
   ```
   AGENT_MODE_MCP_ENABLED=True
   # Tunnels serve https and forward http: lets Django see https (sign-in URLs, CSRF origin check)
   SECURE_PROXY_SSL_HEADER=HTTP_X_FORWARDED_PROTO,https
   CSRF_TRUSTED_ORIGINS=http://localhost:1443,http://localhost:8000,http://localhost:5173
   ```
   Do not set `AGENT_MODE_MCP_BASE_URL` when using tunnels (it pins one host).
5. **Database**: `python manage.py migrate_schemas --shared` (adds `oauth2_provider` 0001–0012 and
   `agent_mode_platform` 0007_mcp). On a fresh DB, also the usual tenant migrations / platform user setup.
6. **Agent Mode builds** need the Claude CLI and an account: `AGENT_MODE_AUTH`, `CLAUDE_CODE_OAUTH_TOKEN`,
   `AGENT_MODE_CLAUDE_BIN` in `.env` (see the AI agents progress file), Node for the app frontends.
7. **App domains must resolve to this machine.** New apps get `<random>.<base domain>` (Platform settings →
   base domain). A build that cannot reach its app pauses and asks for an `/etc/hosts` line. On a server,
   do it once with a wildcard instead (for base domain `zango.local`, say):
   ```
   brew install dnsmasq
   echo 'address=/.zango.local/127.0.0.1' >> $(brew --prefix)/etc/dnsmasq.conf
   sudo brew services start dnsmasq
   sudo mkdir -p /etc/resolver && echo 'nameserver 127.0.0.1' | sudo tee /etc/resolver/zango.local
   ```
   (Avoid a real public domain such as zango.com as the local base domain.)
8. **Run** (each in its own terminal, venv on, from the project folder):
   ```
   python manage.py runserver 0.0.0.0:8000
   celery -A local_dev_project worker -l INFO -Q celery,agent_mode
   brew install cloudflared   # once
   python manage.py dev_tunnels
   ```
   `dev_tunnels` prints the platform's public URL (`https://<random>.trycloudflare.com`, MCP at `/mcp`) and
   one URL per app launched while it runs. URLs change whenever it restarts.
9. **Connect claude.ai**: Settings → Connectors → Add custom connector → the printed `…/mcp` URL (no client
   id/secret) → Connect → sign in to Zango → Allow access. In a chat, switch Zango on in the + menu.
   Claude Code: `claude mcp add --transport http zango <url>/mcp`.
10. **Check**: `python manage.py test zango.tests.apps.agent_mode.test_mcp` (from `backend/test_project`) → 36 OK.

## What exists

### Services — `backend/src/zango/apps/agent_mode/services/`
- `common.py` (in_tenant, in_app, user_label_of), `requirements.py` (create, post_message, save_spec_text, approve,
  discard), `runs.py` (start_run, resume_run, can_resume, continue_run, abort_run, current_phase),
  `scaffolds.py` (create_scaffold, hand_off), `prototypes.py` (render_prototype).
- The console's REST views call these; same messages and status codes.

### MCP — `backend/src/zango/apps/agent_mode/mcp/`
- `config.py` scopes (`apps:read`, `apps:create`, `requirements:write`, `builds:approve`, `credentials:read`;
  all five are the default), base URL, `mcp_route` gate (`AGENT_MODE_MCP_ENABLED` else 404; internal IPs only on
  staging/prod unless `AGENT_MODE_MCP_PUBLIC`).
- `oauth.py` PKCE for public clients, validator, RFC 8414 / 9728 metadata, RFC 7591 `/oauth/register/`
  (redirects: loopback, or https on `AGENT_MODE_MCP_REDIRECT_HOSTS`), consent page with `SCOPE_COPY` wording.
- `templates/agent_mode_mcp/authorize.html` consent page in the console's look (all scopes pre-ticked, app picker).
- `auth.py` Bearer token → platform user + scopes + app allowlist; 401 with `WWW-Authenticate: resource_metadata`.
- `access.py` which apps a caller may see; `session.py` one payload per session with `next_action`
  (wait, answer_questions, review, approve, human_approval, wait_build, user_action, done, failed, discarded).
- `progress.py` while building: `progress` {step of 5, stage, elapsed/typical minutes, milestones, cursor};
  only known runner steps become milestones, so failures never show. `get_build_status(since=cursor)`.
  Retry 60 s while building; `polling_advice` + server instructions: chat clients poll ~3 min, then hand back.
- `tools.py` 19 tools; `server.py` stateless JSON-RPC (no SSE), rate limits, audit (`McpAuditEntry`).
- `preview_links.py` signed `/mcp/preview/<token>/`, 30 min, pinned to the prototype hash.
- `handover.py` app URL (prefers a public tunnel domain: `AGENT_MODE_MCP_APP_DOMAIN_SUFFIXES`, default
  `trycloudflare.com`), roles, test users; passwords via `get_test_credentials` (`credentials:read`).
- Models (public schema, migration `apps/shared/agent_mode/migrations/0007_mcp.py`): McpBuildSession,
  McpClientConsent, McpRegisteredClient, McpAuditEntry.
- Routes (`zango/config/urls_public.py`): `/mcp`, `/oauth/{authorize,token,revoke_token,register}/`, `/.well-known/…`.
- Platform login returns to `/oauth/authorize/…` after sign-in (`platformauth/views.py` `_post_login_url`).

### Commands
- `agent_mode_mcp_client register|token|list|revoke` — register a server client (Slack bot), make a dev token.
- `dev_tunnels` (`apps/shared/platform_settings/management/commands/`, ENV=dev only) — Cloudflare quick
  tunnels for the platform and each new app; the tunnel name is an extra, non-primary domain (the app's own
  domain stays primary: the build agent uses it). `--app NAME` adds an existing app; `--release` removes all.

### Console
- Settings → Connected agents (`console/src/pages/workspace/settings/ConnectedAgentsTab.tsx`, `console/src/api/mcp.ts`;
  APIs in `api/platform/agent_mode_admin/v1/mcp_views.py`). Bundle rebuilt into `backend/src/zango/assets/console`.

### Settings (`config/settings/base.py`)
`OAUTH2_PROVIDER`; env `AGENT_MODE_MCP_ENABLED`, `AGENT_MODE_MCP_PUBLIC`, `AGENT_MODE_MCP_BASE_URL`,
`AGENT_MODE_MCP_PREVIEW_SECONDS`, `AGENT_MODE_MCP_REDIRECT_HOSTS`, `AGENT_MODE_MCP_APP_DOMAIN_SUFFIXES`.

### Tests
- `tests/apps/agent_mode/test_mcp.py` — 36 tests (JSON-RPC, scopes, 401, metadata, redirects, answers, preview
  links, approvability, finished-run states, public app domain, build progress, polling guidance).
- Agent Mode suite: no new failures vs the pre-branch baseline (some pre-existing failures in skill_plugin
  guidance, design goldens and app_templates packs; not touched here).
- `e2e-tests/mcp/oauth_flow.py <base> <email> <password>` (full OAuth + official MCP client),
  `build_flow.py`, `resume_flow.py`.

## Slack bot (not built yet) — how it will connect
Register once: `manage.py agent_mode_mcp_client register --name "Slack bot" --redirect-uri https://<bot>/oauth/zango/callback`
(confidential client: id + secret in the bot's config). Per person: the bot sends a "Connect Zango" button →
`/oauth/authorize/` with a signed `state` tied to the Slack user → the same consent page → callback with a code →
bot exchanges code + secret at `/oauth/token/` → stores access + refresh tokens per Slack user (encrypted) →
calls `/mcp` as that person. Access tokens last 1 h; refresh rotates (save the new refresh token every time).

## API keys (branch `feat/agent-mode-mcp-api-keys`)
Static keys for non-human clients (a Slack bot, another agent), next to OAuth. `Authorization: Bearer zk_…` is
checked first in `mcp/auth.py`; anything else goes the OAuth way. Both give the same `McpCaller`.
- `McpApiKey` (public schema, migration `0008_mcp_api_key`): SHA-256 of the key only, hint, service user, scopes,
  `app_mode` (`own` default / `selected` / `all`), expiry, revoked_at, last_used_at. `client_id` = `apikey_<uuid hex>`,
  so "apps created by this key" reuses `access.py`; a key's sessions are filtered by that client id too.
- `mcp/apikeys.py` create/find/allowlist; admin APIs `mcp/api-keys/` (list, create, revoke, rotate; super admins).
- Console: Settings → Connected agents → API keys (create modal, show-once secret, rotate, revoke).
- Not done: rebuild of the served console bundle; node_modules were absent so the UI is not type-checked yet.

## Follow-ups (not started)
- Webhooks for server agents (signed POST on questions / spec ready / milestone / needs a person / done).
- MCP badge on the app's Agent page.
- Staging: public HTTPS (`AGENT_MODE_MCP_PUBLIC=True`, proxy header or `AGENT_MODE_MCP_BASE_URL`).
- Outside MCP: the analyst's stored chat messages include working notes; its wording says "press Commit for build".

## Log
- 2026-12-12: branch created; DOT installed; P0 refactor + tests green vs baseline; P1–P5 written; migrations applied.
- 2026-12-13: full build over MCP (Leave Desk): questions → spec → approve_and_build → the Claude subscription's
  5-hour limit stopped it; fixes: approve_and_build resumes a stopped build; "building" card ≠ done; platform-email
  lookups. Remaining core failure was the test harness's date picker (not MCP); retrying stopped.
- 2026-12-14: claude.ai over Cloudflare quick tunnels (zango.dev's DNS is on AWS, so no wildcard tunnel);
  `dev_tunnels` + public app domains for MCP. Build progress milestones and polling guidance. Consent page
  redesigned; test-user passwords on by default (user decision). Speaker Events built from claude.ai.
  Finished-build notification: dropped (user decision).
