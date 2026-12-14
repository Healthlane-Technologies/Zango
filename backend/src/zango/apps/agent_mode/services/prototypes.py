"""The open prototype as one HTML page: what the console frame and a signed preview link show.

The app's schema must already be bound.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class PrototypePage:
    etag: str
    parts: dict = field(repr=False)
    soon: list = field(repr=False)
    brand: str | None = None

    def html(self) -> str:
        """Assembled only when needed, so a 304 never pays for it."""
        from zango.apps.agent_mode.prototype import assemble

        return assemble(self.parts, self.soon, self.brand)


def render_prototype(req, *, version=None, baseline: bool = False):
    """``(200, PrototypePage)``, or ``(status, payload)`` when there is nothing to show.

    ``baseline`` shows the current app, before this change (the change edits a
    copy; this is never written). ``version`` pins a saved version.
    Raises ``ValueError``/``TypeError`` for a version that is not a number.
    """
    from zango.apps.agent_mode.models import AgentRequirementVersion
    from zango.apps.agent_mode.prototype import soon_digest, soon_menu, theme_brand

    parts, digest = req.prototype_parts, req.prototype_hash
    spec_text = req.spec_markdown
    if baseline:
        from zango.apps.agent_mode.prototype_changes import current_app_requirement

        base = current_app_requirement(req)
        if base is None:
            return 404, {"message": "There is no current app to compare with."}
        parts, digest, spec_text = (
            base.prototype_parts,
            base.prototype_hash,
            base.spec_markdown,
        )
    if version and not baseline:
        row = AgentRequirementVersion.objects.filter(
            requirement=req, version=int(version)
        ).first()
        if row is None:
            return 404, {"message": "not found"}
        parts, digest = row.prototype_parts, row.prototype_hash
        spec_text = row.spec_markdown
    if not parts:
        return 404, {"message": "There is no prototype yet."}
    # The not-built menu items come from the YAML: they change the page too.
    soon = soon_menu(spec_text)
    # The brand colour is the YAML's app.theme.primary: it changes the page too.
    brand = theme_brand(spec_text)
    etag = f'"{digest}{soon_digest(soon)}{brand or ""}"'
    return 200, PrototypePage(etag=etag, parts=parts, soon=soon, brand=brand)


def prototype_headers(response, etag: str) -> None:
    """The same lock-down the console frame applies, for a direct open too."""
    from zango.apps.agent_mode.prototype import CSP

    response["Content-Security-Policy"] = (
        CSP + "; sandbox allow-scripts allow-popups allow-forms"
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["ETag"] = etag
    response["Cache-Control"] = "private, no-cache"
