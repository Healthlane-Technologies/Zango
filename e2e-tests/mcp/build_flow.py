"""Drive one app from description to live app over MCP, following next_action.

Usage: python build_flow.py <base_url>   (reads token.txt written by oauth_flow.py; keep it out of git)
Answers like a business user: the analyst's pre-selected option, else the first one;
open decisions get the recommended answer.
"""

import asyncio
import json
import sys
import time

from pathlib import Path


BASE = sys.argv[1].rstrip("/")
TOKEN = (Path(__file__).parent / "token.txt").read_text().strip()
IDEA = (
    "A simple leave request tracker for a 40-person office. Employees ask for leave with "
    "dates, type (annual, sick, unpaid) and a reason. Their manager approves or rejects it "
    "with a comment. HR sees every request and each employee's remaining annual leave."
)
DEADLINE = time.time() + 3 * 3600


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def pick(q):
    if q.get("selected"):
        return q["selected"] if q.get("type") == "multi" else q["selected"][0]
    return [q["options"][0]] if q.get("type") == "multi" else q["options"][0]


async def main():
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async def call(session, name, args):
        res = await session.call_tool(name, args)
        body = json.loads(res.content[0].text)
        if res.isError:
            log(f"   {name} refused: {body.get('error')}")
        return res.isError, body

    headers = {"Authorization": f"Bearer {TOKEN}"}
    async with streamablehttp_client(f"{BASE}/mcp", headers=headers, timeout=120) as (
        read,
        write,
        _,
    ):
        async with ClientSession(read, write) as session:
            await session.initialize()
            err, s = await call(
                session,
                "create_app",
                {
                    "prompt": IDEA,
                    "app_name": "Leave Desk",
                    "idempotency_key": f"e2e-{int(time.time())}",
                },
            )
            assert not err, s
            sid = s["session_id"]
            log(f"session {sid}")
            last, fixes, answered_rounds = None, 0, 0
            while time.time() < DEADLINE:
                state = (
                    s["stage"],
                    s["next_action"],
                    (s.get("build") or {}).get("phase"),
                )
                if state != last:
                    log(
                        f"stage={s['stage']} next={s['next_action']} phase={state[2]} app={(s.get('app') or {}).get('name')}"
                    )
                    if s.get("message"):
                        log("   message: " + s["message"][:300].replace("\n", " "))
                    if s.get("preview"):
                        log(
                            f"   preview: {s['preview']['url'][:90]}… (rev {s['preview'].get('revision')})"
                        )
                    last = state
                na = s["next_action"]
                if na in ("wait", "wait_build"):
                    await asyncio.sleep(s.get("retry_after_seconds") or 10)
                    err, s = await call(session, "get_session", {"session_id": sid})
                elif na == "answer_questions":
                    answered_rounds += 1
                    args = {"session_id": sid}
                    if s["questions"]:
                        args["answers"] = {q["id"]: pick(q) for q in s["questions"]}
                        log(
                            f"   answering {len(s['questions'])} questions: {args['answers']}"
                        )
                    if s["open_decisions"]:
                        args["decisions"] = {
                            d["id"]: (
                                d.get("recommended")
                                or (d.get("options") or ["Use your best judgement"])[0]
                            )
                            for d in s["open_decisions"]
                        }
                        log(f"   answering {len(s['open_decisions'])} decisions")
                    if not s["questions"] and not s["open_decisions"]:
                        args["message"] = (
                            "That sounds right. Please go ahead and write the spec and the preview."
                        )
                        log("   replying in words")
                    if answered_rounds > 12:
                        args.setdefault(
                            "message",
                            "Please finish the spec now with sensible defaults.",
                        )
                    err, s2 = await call(session, "answer_questions", args)
                    s = (
                        s2
                        if not err
                        else (await call(session, "get_session", {"session_id": sid}))[
                            1
                        ]
                    )
                    if err:
                        await asyncio.sleep(10)
                elif na == "review":
                    fixes += 1
                    if fixes > 4:
                        log("   giving up on review fixes")
                        return 2
                    blocker = s.get("blocker") or {}
                    log(f"   review blocker: {blocker.get('message')}")
                    err, s = await call(
                        session,
                        "answer_questions",
                        {
                            "session_id": sid,
                            "message": "Before we build: "
                            + (blocker.get("message") or "please finish the spec."),
                        },
                    )
                    if err:
                        await asyncio.sleep(15)
                        err, s = await call(session, "get_session", {"session_id": sid})
                elif na == "approve":
                    err, sp = await call(session, "get_spec", {"session_id": sid})
                    log(
                        f"   spec: format={sp.get('format')} revision={sp.get('revision')} chars={len(sp.get('spec',''))} flags={len(sp.get('flags') or [])}"
                    )
                    err, s = await call(
                        session, "approve_and_build", {"session_id": sid}
                    )
                    if err:
                        await asyncio.sleep(15)
                        err, s = await call(session, "get_session", {"session_id": sid})
                elif na == "user_action":
                    log(
                        f"   build paused: {s['pending_actions']}; skipping the waiting checks"
                    )
                    err, s = await call(
                        session, "continue_build", {"session_id": sid, "skip": True}
                    )
                    if err:
                        await asyncio.sleep(15)
                        err, s = await call(session, "get_session", {"session_id": sid})
                elif na == "done":
                    log(f"LIVE: {json.dumps(s['app'])}")
                    err, creds = await call(
                        session, "get_test_credentials", {"app_id": s["app"]["id"]}
                    )
                    users = (creds.get("app") or {}).get("test_users") or []
                    log(
                        f"   test users: {[(u['email'], u['role'], bool(u.get('password'))) for u in users]}"
                    )
                    return 0
                elif na in ("failed", "discarded", "human_approval"):
                    log(f"STOPPED: {na}: {s.get('message')}")
                    return 1
                else:
                    log(f"unexpected next_action {na}")
                    return 1
            log("timed out")
            return 1


sys.exit(asyncio.run(main()))
