"""Errors a tool reports back to the calling agent as a tool result (isError)."""


class ToolError(Exception):
    """Something the caller can act on: a missing scope, an unknown app, a refusal."""

    def __init__(self, message: str, *, data: dict | None = None, status: int = 400):
        super().__init__(message)
        self.message = message
        self.data = data or {}
        self.status = status


def from_service(code: int, payload: dict) -> ToolError:
    """A refused service call ``(status, payload)`` as a ToolError the agent can read."""
    payload = dict(payload or {})
    message = payload.pop("message", "") or "The request was refused."
    return ToolError(message, data=payload, status=code)
