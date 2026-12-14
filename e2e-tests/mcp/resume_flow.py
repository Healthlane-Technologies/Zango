"""Follow an existing session to the end. Usage: python resume.py <base> <session_id>"""

import asyncio
import json
import sys
import time

from pathlib import Path


BASE, SID = sys.argv[1].rstrip("/"), sys.argv[2]
TOKEN = (Path(__file__).parent / "token.txt").read_text().strip()


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


async def main():
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async with streamablehttp_client(
        f"{BASE}/mcp", headers={"Authorization": f"Bearer {TOKEN}"}, timeout=120
    ) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            last, retried = None, False
            while True:
                res = await s.call_tool("get_build_status", {"session_id": SID})
                b = json.loads(res.content[0].text)
                st = (
                    b.get("stage"),
                    b.get("next_action"),
                    (b.get("build") or {}).get("phase"),
                    (b.get("build") or {}).get("status"),
                )
                if st != last:
                    log(f"{st} {b.get('message','')[:300]!r}")
                    last = st
                na = b.get("next_action")
                if na == "wait_build":
                    await asyncio.sleep(b.get("retry_after_seconds") or 20)
                    continue
                if na == "user_action":
                    log(f"paused: {b['pending_actions']} -> continue_build skip")
                    res = await s.call_tool(
                        "continue_build", {"session_id": SID, "skip": True}
                    )
                    continue
                if na == "done":
                    log("LIVE " + json.dumps(b["app"]))
                    res = await s.call_tool(
                        "get_test_credentials", {"app_id": b["app"]["id"]}
                    )
                    c = json.loads(res.content[0].text)
                    log(
                        "creds: "
                        + json.dumps(
                            [
                                (u["email"], u["role"], bool(u.get("password")))
                                for u in c["app"]["test_users"]
                            ]
                        )
                    )
                    return 0
                if na == "failed" and b.get("can_retry") and not retried:
                    retried = True
                    log(
                        f"failed, resumable={(b.get('build') or {}).get('resumable')} -> approve_and_build"
                    )
                    res = await s.call_tool("approve_and_build", {"session_id": SID})
                    nb = json.loads(res.content[0].text)
                    log(
                        f"   -> run {(nb.get('build') or {}).get('run_id')} next={nb.get('next_action')} err={res.isError}"
                    )
                    continue
                log("STOP " + json.dumps(b)[:1500])
                return 1


sys.exit(asyncio.run(main()))
