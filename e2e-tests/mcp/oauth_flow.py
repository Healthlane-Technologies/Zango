"""Walk the MCP OAuth flow like Claude does, then list tools with the official MCP client.

Usage: python oauth_flow.py <base_url> <email> <password>
Writes the access token to token.txt next to this script.
"""

import asyncio
import base64
import hashlib
import json
import re
import secrets
import sys

from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests


BASE, EMAIL, PASSWORD = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
REDIRECT = "http://localhost:47615/callback"
HERE = Path(__file__).parent


def step(msg):
    print(f"--> {msg}")


s = requests.Session()

# 1. Knock: 401 points at the resource metadata.
r = s.post(
    f"{BASE}/mcp",
    json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
)
assert r.status_code == 401, r.status_code
meta_url = re.search(
    r'resource_metadata="([^"]+)"', r.headers["WWW-Authenticate"]
).group(1)
step(f"401, resource metadata at {meta_url}")

# 2. Discover.
prm = s.get(meta_url).json()
asm = s.get(
    prm["authorization_servers"][0] + "/.well-known/oauth-authorization-server"
).json()
step(f"authorization server {asm['issuer']}")

# 3. Register (public client, PKCE).
reg = s.post(
    asm["registration_endpoint"],
    json={
        "client_name": "E2E test client",
        "redirect_uris": [REDIRECT],
        "token_endpoint_auth_method": "none",
    },
).json()
client_id = reg["client_id"]
step(f"registered client {client_id}")

# 4. Authorize: not logged in -> login page.
verifier = secrets.token_urlsafe(64)
challenge = (
    base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    .rstrip(b"=")
    .decode()
)
state = secrets.token_urlsafe(16)
params = {
    "response_type": "code",
    "client_id": client_id,
    "redirect_uri": REDIRECT,
    "code_challenge": challenge,
    "code_challenge_method": "S256",
    "state": state,
    "scope": "apps:read apps:create requirements:write builds:approve credentials:read",
    "resource": prm["resource"],
}
auth_url = asm["authorization_endpoint"] + "?" + urlencode(params)
r = s.get(auth_url, allow_redirects=False)
assert r.status_code == 302 and "/auth/login/" in r.headers["Location"], (
    r.status_code,
    r.headers.get("Location"),
)
login_url = (
    BASE + r.headers["Location"]
    if r.headers["Location"].startswith("/")
    else r.headers["Location"]
)
step(f"redirected to login: {login_url[:80]}…")

# 5. Log in with the platform login form.
page = s.get(login_url)
csrf = s.cookies.get("csrftoken")
r = s.post(
    login_url,
    data={"username": EMAIL, "password": PASSWORD, "csrfmiddlewaretoken": csrf},
    headers={"Referer": login_url},
    allow_redirects=False,
)
assert r.status_code == 302, (r.status_code, r.text[:400])
step(f"logged in, back to {r.headers['Location'][:60]}…")

# 6. Consent page.
r = s.get(
    BASE + r.headers["Location"]
    if r.headers["Location"].startswith("/")
    else r.headers["Location"],
    allow_redirects=False,
)
assert r.status_code == 200 and "authorizationForm" in r.text, (
    r.status_code,
    r.text[:500],
)
hidden = dict(
    re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', r.text)
)
step(f"consent page shows: {re.search(r'<h1>(.*?)</h1>', r.text).group(1)}")
form = {
    **{k: v.replace("&amp;", "&") for k, v in hidden.items()},
    "csrfmiddlewaretoken": s.cookies.get("csrftoken"),
    "granted": [
        "apps:read",
        "apps:create",
        "requirements:write",
        "builds:approve",
        "credentials:read",
    ],
    "limit_apps": "",
    "allow": "Authorize",
}
r = s.post(r.url, data=form, headers={"Referer": r.url}, allow_redirects=False)
assert r.status_code == 302 and r.headers["Location"].startswith(REDIRECT), (
    r.status_code,
    r.headers.get("Location"),
    r.text[:400],
)
q = parse_qs(urlparse(r.headers["Location"]).query)
assert q["state"][0] == state
code = q["code"][0]
step("approved; got an authorization code")

# 7. Token.
tok = requests.post(
    asm["token_endpoint"],
    data={
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT,
        "client_id": client_id,
        "code_verifier": verifier,
        "resource": prm["resource"],
    },
).json()
assert "access_token" in tok, tok
step(
    f"token: scope={tok['scope']!r} expires_in={tok['expires_in']} refresh={'refresh_token' in tok}"
)

# 8. Refresh works and rotates.
ref = requests.post(
    asm["token_endpoint"],
    data={
        "grant_type": "refresh_token",
        "refresh_token": tok["refresh_token"],
        "client_id": client_id,
    },
).json()
assert "access_token" in ref and ref["refresh_token"] != tok["refresh_token"], ref
step("refresh token rotated")
(HERE / "token.txt").write_text(ref["access_token"])


# 9. The official MCP client over Streamable HTTP.
async def mcp_check():
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    headers = {"Authorization": f"Bearer {ref['access_token']}"}
    async with streamablehttp_client(f"{BASE}/mcp", headers=headers) as (
        read,
        write,
        _,
    ):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            step(
                f"MCP initialize: {init.serverInfo.name} protocol {init.protocolVersion}"
            )
            tools = await session.list_tools()
            step(f"{len(tools.tools)} tools: {', '.join(t.name for t in tools.tools)}")
            res = await session.call_tool("list_apps", {})
            apps = json.loads(res.content[0].text)["apps"]
            step(f"list_apps: {len(apps)} apps, e.g. {[a['name'] for a in apps[:3]]}")
            res = await session.call_tool("list_templates", {})
            tpls = json.loads(res.content[0].text)["templates"]
            step(f"list_templates: {[t['slug'] for t in tpls][:8]}")
            prompts = await session.list_prompts()
            step(f"prompts: {[p.name for p in prompts.prompts]}")


asyncio.run(mcp_check())
print("OK")
