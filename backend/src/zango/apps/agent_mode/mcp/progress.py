"""How far a running build has got, in the words the app's creator would use.

The run records what its runner does (``sys`` and ``post_step`` events) and a
coarse phase on every event. Those are technical ("Running studio:ws_migrate")
and include the checks that failed; the creator sees progress, never failures.
So only known steps are translated into milestones here, and anything not
listed (test results, reported issues, rate-limit notes) is left out.

``cursor`` is the newest milestone's event number: an agent passes it back as
``since`` and hears only what happened after it.
"""

from __future__ import annotations

import re

from django.db.models import Min
from django.utils import timezone


STAGES = [
    ("preparing", "Getting ready"),
    ("planning", "Planning the build"),
    ("building", "Writing the app"),
    ("checking", "Trying the app out and fixing what it finds"),
    ("finishing", "Finishing up"),
]
_STAGE_INDEX = {key: i for i, (key, _) in enumerate(STAGES)}

# Rough, for setting expectations only.
TYPICAL_MINUTES = {"new_app": 60, "change": 25}

# The run's own phase, the first time it is seen.
_PHASES = {
    "planning": ("Planning the build", "planning"),
    "building": ("Writing the app's code", "building"),
    "wiring": ("Connecting the pages and menus", "building"),
    "applying": ("Applying the changes to the app", "building"),
    "users": ("Creating roles and test users", "building"),
}

# Runner steps worth telling someone about. First match wins.
_STEPS = [
    (re.compile(r"^Starting Agent Mode"), "Build started", "preparing"),
    (
        re.compile(r"^Running studio:frontend:scaffold"),
        "Setting up the app's screens",
        "preparing",
    ),
    (re.compile(r"^Running studio:ws_migrate"), "Setting up the database", "building"),
    (
        re.compile(r"^Running studio:platform:users"),
        "Creating roles and test users",
        "building",
    ),
    (re.compile(r"^Running studio:test:ui"), "Trying the app in a browser", "checking"),
    (re.compile(r"^Running studio:demo_data"), "Adding sample data", "checking"),
    (
        re.compile(r"^Running studio:test:design"),
        "Comparing the screens with your preview",
        "checking",
    ),
    (re.compile(r"^Checking a build slice: (?P<parts>.+?)\.?$"), None, "checking"),
    (re.compile(r"^Restarting the app worker"), "Finishing up", "finishing"),
]


def _part_name(part: str) -> str:
    bits = part.strip().split(".")
    if not bits or not bits[0]:
        return ""
    words = (bits[-1] if len(bits) > 1 else bits[0]).replace("_", " ").strip()
    if bits[0] == "kit":
        return "the look and feel"
    if bits[0] == "pages":
        return f"the {words} page"
    if bits[0] == "entities":
        return f"{words} records"
    return words


def _slice_label(parts: str) -> str:
    names = list(
        dict.fromkeys(n for n in (_part_name(p) for p in parts.split(",")) if n)
    )
    if not names:
        return "Re-checking the app"
    shown = names[:3]
    text = ", ".join(shown[:-1]) + (" and " if len(shown) > 1 else "") + shown[-1]
    if len(names) > 3:
        text += f" and {len(names) - 3} more"
    return f"Checking {text}"


def milestones(run) -> list[dict]:
    """Every milestone so far, oldest first: [{seq, at, label, stage}]."""
    from zango.apps.agent_mode.models import AgentRunEvent

    found = []
    phases = (
        AgentRunEvent.objects.filter(run_id=run.id)
        .values("phase")
        .annotate(seq=Min("seq"), at=Min("ts"))
    )
    for row in phases:
        known = _PHASES.get(row["phase"])
        if known:
            found.append(
                {
                    "seq": row["seq"],
                    "at": row["at"],
                    "label": known[0],
                    "stage": known[1],
                }
            )

    rows = (
        AgentRunEvent.objects.filter(run_id=run.id, kind__in=["sys", "post_step"])
        .exclude(message__startswith="Rate limit")
        .order_by("seq")
        .values_list("seq", "ts", "message")
    )
    for seq, at, message in rows:
        text = (message or "").strip()
        for pattern, label, stage in _STEPS:
            match = pattern.match(text)
            if match:
                if label is None:
                    label = _slice_label(match.group("parts"))
                found.append({"seq": seq, "at": at, "label": label, "stage": stage})
                break

    found.sort(key=lambda m: m["seq"])
    # A step that repeats (each fix round re-runs the browser checks) is told once.
    seen, out = set(), []
    for m in found:
        if m["label"] in seen:
            continue
        seen.add(m["label"])
        out.append(m)
    return out


def progress(run, *, kind: str, since: int | None = None, limit: int = 6) -> dict:
    """The ``progress`` block of a running build's status."""
    all_ = milestones(run)
    stage = max((_STAGE_INDEX[m["stage"]] for m in all_), default=0)
    if since is None:
        new = all_[-limit:]
    else:
        # Everything since the agent last looked, up to a sane cap.
        new = [m for m in all_ if m["seq"] > since][-max(limit, 10) :]

    started = run.started_at
    elapsed = int((timezone.now() - started).total_seconds() // 60) if started else 0
    typical = TYPICAL_MINUTES.get(kind, TYPICAL_MINUTES["new_app"])
    return {
        "step": stage + 1,
        "of": len(STAGES),
        "stage": STAGES[stage][1],
        "started": bool(started),
        "elapsed_minutes": elapsed,
        "typical_minutes": typical,
        "milestones": [
            {"at": m["at"].isoformat() if m["at"] else None, "label": m["label"]}
            for m in new
        ],
        "cursor": all_[-1]["seq"] if all_ else (since or 0),
    }


def status_line(p: dict) -> str:
    if not p["started"]:
        return "The build is queued and will start shortly."
    line = f"{p['stage']} (step {p['step']} of {p['of']}), {p['elapsed_minutes']} min so far."
    if p["elapsed_minutes"] < p["typical_minutes"]:
        line += f" This usually takes about {p['typical_minutes']} min."
    return line
