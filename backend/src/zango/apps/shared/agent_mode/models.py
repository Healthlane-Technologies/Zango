"""Platform-level Agent Mode configuration — public schema, singleton.

Agent Mode is a platform-operator capability, so its Anthropic credentials
live once in the public schema rather than per-tenant. The encrypted-blob
pattern is the same one ``AppLLMProvider`` uses (``zango.ai.encryption``,
backed by Zango's Fernet ``FIELD_ENCRYPTION_KEY``).

The plaintext key is decrypted only in memory, at the moment a run starts,
and is never returned by any API path — see ``masked_config()``.
"""

from __future__ import annotations

import uuid

from django.db import models

from zango.core.model_mixins import FullAuditMixin


class AgentModeSettings(FullAuditMixin):
    """Singleton (singleton_id=1) platform configuration for Agent Mode."""

    SECRET_FIELDS = ["api_key", "auth_token", "aws_secret_access_key"]

    singleton_id = models.PositiveSmallIntegerField(
        default=1, unique=True, editable=False
    )
    is_enabled = models.BooleanField(default=False)
    provider = models.CharField(max_length=16, default="anthropic")
    config_encrypted = models.BinaryField(null=True, blank=True)

    # --- build agent (phase 2: implements the approved spec) --------------
    default_model = models.CharField(max_length=64, blank=True, default="")
    default_effort = models.CharField(max_length=16, blank=True, default="")
    max_run_seconds = models.PositiveIntegerField(default=1800)
    max_turns = models.PositiveIntegerField(null=True, blank=True)

    # --- analyst agent (phase 1: gathers the requirement) -----------------
    # Configured separately because the two do very different work: the
    # analyst reads and asks questions in short turns, so it rarely needs the
    # same model or budget as a build that writes dozens of files.
    analyst_model = models.CharField(max_length=64, blank=True, default="")
    analyst_effort = models.CharField(max_length=16, blank=True, default="")
    analyst_budget_usd = models.DecimalField(
        max_digits=10, decimal_places=4, null=True, blank=True
    )
    analyst_max_turns = models.PositiveIntegerField(null=True, blank=True)

    # --- behaviour --------------------------------------------------------
    allow_frontend_build = models.BooleanField(default=False)
    ensure_packages = models.BooleanField(default=True)
    max_budget_usd = models.DecimalField(
        max_digits=10, decimal_places=4, null=True, blank=True
    )
    monthly_budget_usd = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )

    is_validated = models.BooleanField(default=False)
    last_validated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "agent_mode_platform_settings"
        verbose_name = "Agent Mode settings"
        verbose_name_plural = "Agent Mode settings"

    @classmethod
    def load(cls) -> "AgentModeSettings | None":
        return cls.objects.filter(singleton_id=1).first()

    def get_config(self) -> dict:
        """Decrypt the stored config. In-memory only — never serialize this."""
        if not self.config_encrypted:
            return {}
        from zango.ai.encryption import decrypt_config

        return decrypt_config(self.config_encrypted)

    def set_config(self, config: dict) -> None:
        from zango.ai.encryption import encrypt_config

        self.config_encrypted = encrypt_config(config)

    def masked_config(self) -> dict:
        """Config with every secret masked. The only API-safe accessor."""
        from zango.ai.encryption import mask_config

        return mask_config(self.get_config(), self.SECRET_FIELDS)

    def __str__(self) -> str:
        state = "enabled" if self.is_enabled else "disabled"
        return f"Agent Mode settings ({self.provider}, {state})"


class ScaffoldStatus(models.TextChoices):
    """Lifecycle of a "Build with Agent" hand-off.

    Short-lived: it exists only to carry a one-line ask from the platform
    landing page to a requirement conversation inside a brand-new app.
    """

    NAMING = "naming", "Choosing a name"
    CREATING = "creating", "Creating the app"
    READY = "ready", "Ready"
    FAILED = "failed", "Failed"


SCAFFOLD_TERMINAL_STATUSES = frozenset({ScaffoldStatus.READY, ScaffoldStatus.FAILED})


class AgentAppScaffold(FullAuditMixin):
    """One "describe it and the agent builds it" hand-off.

    Lives in the public schema because it is created *before* the app exists —
    there is no tenant schema to write to yet. Once the app is deployed the
    conversation moves into that app's own ``AgentRequirement``, and this row
    is only a breadcrumb linking the two (so a page reload mid-creation can
    pick the thread back up).
    """

    object_uuid = models.UUIDField(
        default=uuid.uuid4, unique=True, db_index=True, editable=False
    )
    prompt = models.TextField()
    status = models.CharField(
        max_length=16,
        choices=ScaffoldStatus.choices,
        default=ScaffoldStatus.NAMING,
        db_index=True,
    )

    # Chosen by the agent, validated against the tenant-name rules.
    app_name = models.CharField(max_length=30, blank=True, default="")
    app_label = models.CharField(max_length=120, blank=True, default="")
    app_description = models.TextField(blank=True, default="")
    name_source = models.CharField(max_length=16, blank=True, default="")

    # The app this became, and the workspace-init task to watch.
    app_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    init_task_id = models.CharField(max_length=64, blank=True, default="")

    # The requirement conversation the user is handed off to.
    requirement_uuid = models.UUIDField(null=True, blank=True)

    # The reference journey the user asked to start from ("" = agent's choice).
    reference_id = models.CharField(max_length=64, blank=True, default="")
    # "open" starts the app's requirement with a free HTML prototype.
    preview_mode = models.CharField(max_length=8, blank=True, default="kit")

    # The template the user started from, pinned at creation; null for a
    # from-scratch app.
    template_version = models.ForeignKey(
        "app_templates.AppTemplateVersion",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="scaffolds",
    )

    celery_task_id = models.CharField(max_length=64, blank=True, default="")
    error_message = models.TextField(blank=True, default="")
    created_by_label = models.CharField(max_length=255, blank=True, default="")
    # Who asked for the app. They are given access to it once it exists, so a
    # regular member can open what they built (super admins see every app anyway).
    created_by_user = models.ForeignKey(
        "auth.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        db_table = "agent_mode_app_scaffold"
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "-created_at"])]

    def __str__(self) -> str:
        return f"Scaffold {self.object_uuid} ({self.status})"

    @property
    def is_terminal(self) -> bool:
        return self.status in SCAFFOLD_TERMINAL_STATUSES

    def fail(self, message: str) -> None:
        self.status = ScaffoldStatus.FAILED
        self.error_message = (message or "")[:2000]
        self.save(update_fields=["status", "error_message", "modified_at"])


class AgentScaffoldDocument(models.Model):
    """A document uploaded with a "describe it" hand-off, before the app exists.

    Copied into the app's requirement at hand-off (AgentRequirementDocument).
    """

    scaffold = models.ForeignKey(
        AgentAppScaffold, on_delete=models.CASCADE, related_name="documents"
    )
    name = models.CharField(max_length=160)
    content_type = models.CharField(max_length=120)
    size = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64)
    data = models.BinaryField()
    extracted_text = models.TextField(blank=True, default="")
    pages = models.PositiveIntegerField(default=0)
    sheets = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "agent_mode_scaffold_document"
        ordering = ["scaffold", "pk"]


# ---------------------------------------------------------------------------
# Agent Mode over MCP (public schema: a session starts before its app exists,
# and the people and OAuth clients behind it live here too).
# ---------------------------------------------------------------------------


class McpSessionKind(models.TextChoices):
    NEW_APP = "new_app", "New app"
    CHANGE = "change", "Change to an existing app"


class McpBuildSession(models.Model):
    """One piece of work an MCP client drives, from the first ask to a live app.

    Only links: the state is always read from the scaffold, requirement and
    run it points at (``zango.apps.agent_mode.mcp.session``), never copied.
    """

    object_uuid = models.UUIDField(
        default=uuid.uuid4, unique=True, db_index=True, editable=False
    )
    kind = models.CharField(
        max_length=16, choices=McpSessionKind.choices, default=McpSessionKind.NEW_APP
    )
    user = models.ForeignKey(
        "auth.User", on_delete=models.CASCADE, related_name="mcp_build_sessions"
    )
    client_id = models.CharField(max_length=100, db_index=True)
    client_name = models.CharField(max_length=255, blank=True, default="")
    scaffold = models.ForeignKey(
        AgentAppScaffold,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mcp_sessions",
    )
    app_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    requirement_uuid = models.UUIDField(null=True, blank=True)
    run_uuid = models.UUIDField(null=True, blank=True)
    title = models.CharField(max_length=255, blank=True, default="")
    idempotency_key = models.CharField(max_length=128, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "agent_mode_mcp_session"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "client_id", "idempotency_key"],
                condition=~models.Q(idempotency_key=""),
                name="agent_mode_mcp_session_idempotent",
            )
        ]

    def __str__(self):
        return f"MCP session {self.object_uuid} ({self.kind})"


class McpClientConsent(models.Model):
    """What a person granted one OAuth client, beyond its scopes.

    ``app_uuids`` empty means every app the person can open; otherwise only
    these (plus apps the client itself creates). For a client-credentials
    client, ``user`` is the service user the client acts as.
    """

    user = models.ForeignKey(
        "auth.User", on_delete=models.CASCADE, related_name="mcp_consents"
    )
    client_id = models.CharField(max_length=100, db_index=True)
    app_uuids = models.JSONField(default=list, blank=True)
    scopes = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "agent_mode_mcp_consent"
        constraints = [
            models.UniqueConstraint(
                fields=["user", "client_id"], name="agent_mode_mcp_consent_unique"
            )
        ]


class McpRegisteredClient(models.Model):
    """How an OAuth client came to exist: self-registered (RFC 7591) or added by an admin."""

    client_id = models.CharField(max_length=100, unique=True)
    dynamic = models.BooleanField(default=False)
    registered_from = models.CharField(max_length=64, blank=True, default="")
    software = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "agent_mode_mcp_client"


class McpAuditEntry(models.Model):
    """One MCP tool call: who, through which client, on which app, and how it went."""

    user = models.ForeignKey(
        "auth.User",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mcp_audit_entries",
    )
    client_id = models.CharField(max_length=100, blank=True, default="")
    tool = models.CharField(max_length=64)
    app_uuid = models.UUIDField(null=True, blank=True, db_index=True)
    session_uuid = models.UUIDField(null=True, blank=True)
    ok = models.BooleanField(default=True)
    status = models.PositiveSmallIntegerField(default=200)
    message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "agent_mode_mcp_audit"
        ordering = ["-created_at"]


class McpApiKeyAppMode(models.TextChoices):
    OWN = "own", "Only apps created with this key"
    SELECTED = "selected", "Apps created with this key, plus selected apps"
    ALL = "all", "Every app its service user can open"


class McpApiKey(models.Model):
    """A static key for a non-human MCP client (a Slack bot, another agent).

    The key acts as ``user``, a dedicated service user, and is only ever stored
    as a hash: the full value is shown once, when an admin creates it.
    ``client_id`` is what the key looks like to the rest of MCP (sessions,
    audit, the app allowlist), so "apps created by this key" needs no new code.
    """

    PREFIX = "zk_"

    object_uuid = models.UUIDField(
        default=uuid.uuid4, unique=True, db_index=True, editable=False
    )
    name = models.CharField(max_length=120)
    key_hash = models.CharField(max_length=64, unique=True)
    key_hint = models.CharField(max_length=16, help_text="Start and end, for display.")
    user = models.ForeignKey(
        "auth.User", on_delete=models.CASCADE, related_name="mcp_api_keys"
    )
    scopes = models.CharField(max_length=255, blank=True, default="")
    app_mode = models.CharField(
        max_length=16,
        choices=McpApiKeyAppMode.choices,
        default=McpApiKeyAppMode.OWN,
    )
    app_uuids = models.JSONField(default=list, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by_label = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "agent_mode_mcp_api_key"
        ordering = ["-created_at"]

    def __str__(self):
        return f"API key {self.name} ({self.key_hint})"

    @property
    def client_id(self) -> str:
        return f"apikey_{self.object_uuid.hex}"

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None
