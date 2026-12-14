import os

from datetime import timedelta

import environ

from celery.schedules import crontab

import zango
import zango.apps.tasks.tasks  # noqa

from zango.core.utils import generate_lockout_response


# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = True

ALLOWED_HOSTS = []


# Application definition


SHARED_APPS = [
    "django_tenants",  # mandatory
    # 'zelthy',
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.admin",
    "crispy_forms",
    "crispy_bootstrap5",
    "debug_toolbar",
    # 'phonenumber_field',
    # 'django_otp',
    # 'django_otp.plugins.otp_static',
    # 'django_otp.plugins.otp_totp',
    "axes",
    "session_security",
    "django_celery_beat",
    "django_celery_results",
    "rest_framework",
    "knox",
    "django_recaptcha",
    "zango.apps.shared.tenancy",
    "zango.apps.shared.platformauth",
    "zango.apps.shared.platform_logs",
    "zango.apps.shared.agent_mode",
    "zango.apps.shared.platform_settings",
    "zango.apps.shared.app_templates",
    # OAuth 2.1 authorization server for the Agent Mode MCP endpoint (public schema).
    "oauth2_provider",
]


TENANT_APPS = [
    # The following Django contrib apps must be in TENANT_APPS
    "django.contrib.contenttypes",
    "zango.apps.appauth",
    "zango.apps.permissions",
    "zango.apps.object_store",
    "zango.apps.dynamic_models",
    "zango.apps.tasks",
    "zango.apps.code_execution",
    "zango.apps.auditlogs",
    "zango.apps.accesslogs",
    "zango.apps.release",
    "zango.apps.secrets",
    "zango.apps.ai",
    "zango.apps.agent_mode",
    "corsheaders",
    "crispy_forms",
    "crispy_bootstrap5",
    "debug_toolbar",
    "crispy_forms",
    "django_celery_results",
    # "cachalot",
    "axes",
    "django_recaptcha",
    "allauth",
    "allauth.account",
    "allauth.headless",
    "allauth.mfa",
    "allauth.usersessions",
    "django.contrib.humanize",
]

INSTALLED_APPS = list(SHARED_APPS) + [
    app for app in TENANT_APPS if app not in SHARED_APPS
]

TENANT_MODEL = "tenancy.TenantModel"
TENANT_DOMAIN_MODEL = "tenancy.Domain"


MIDDLEWARE = [
    "zango.middleware.tenant.ZangoTenantMainMiddleware",
    # Must stay directly below ZangoTenantMainMiddleware: the
    # check_request_enabled receiver resolves request.tenant, and it must
    # still run before any middleware that can short-circuit a response.
    "corsheaders.middleware.CorsMiddleware",
    # 'zango.middleware.context_middleware.SimpleContextMiddleware',
    # 'zango.middleware.tenant_url_switch.url_switch_middleware',
    # 'django_tenants.middleware.main.TenantMainMiddleware',
    # Capture print()/stdout writes from views & helpers into a logger
    # so they pick up the verbose formatter + tenant prefix. Placed
    # immediately after tenant binding so connection.tenant is set by
    # the time any captured print is forwarded to a logger.
    "zango.apps.shared.platform_logs.middleware.RequestPrintCaptureMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "zango.middleware.token.TokenMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "zango.middleware.session_security.SessionSecurityMiddleware",
    "zango.middleware.request.UserRoleAndAppObjectAssignmentMiddleware",
    # 'zango.middleware.middleware.SetUserRoleMiddleWare',
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "debug_toolbar.middleware.DebugToolbarMiddleware",
    "zango.middleware.tenant.TimezoneMiddleware",
    "zango.apps.auditlogs.middleware.AuditlogMiddleware",
    "axes.middleware.AxesMiddleware",
    "zango.middleware.telemetry.OtelZangoContextMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "allauth.usersessions.middleware.UserSessionsMiddleware",
]

AUTHENTICATION_BACKENDS = (
    "axes.backends.AxesStandaloneBackend",
    "zango.apps.shared.platformauth.auth_backend.PlatformUserModelBackend",
    "zango.apps.appauth.auth_backend.AppUserModelBackend",
)

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework.authentication.SessionAuthentication",
        "zango.apps.appauth.auth_backend.KnoxTokenAuthBackend",
    ),
}

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": False,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
            # 'builtins': [
            #     'django.contrib.staticfiles',  # Add this line
            # ],
            "loaders": [
                "zango.core.template_loader.AppTemplateLoader",
                (
                    "django.template.loaders.filesystem.Loader",
                    [os.path.join(os.path.dirname(zango.__file__), "templates")],
                ),
                "django.template.loaders.app_directories.Loader",
            ],
        },
    },
]


DATABASE_ROUTERS = ("django_tenants.routers.TenantSyncRouter",)

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


MIGRATION_MODULES = {}
RUNNING_ZMAKEMIGRATIONS = False

INTERNAL_IPS = [
    # ...
    "127.0.0.1",
    # ...
]

# DEBUG_TOOLBAR_PANELS += ['cachalot.panels.CachalotPanel',]

CACHALOT_ENABLED = False

STATIC_URL = "static/"
STATICFILES_DIRS = [os.path.join(os.path.dirname(zango.__file__), "assets")]


CRISPY_ALLOWED_TEMPLATE_PACKS = (
    "ukcrisp",
    "uni_form",
    "bootstrap5",
)

CRISPY_TEMPLATE_PACK = "bootstrap5"

SESSION_COOKIE_NAME = "zangocookie"
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

LOGOUT_REDIRECT_URL = "/auth/login"

PASSWORD_MIN_LENGTH = 8
PASSWORD_NO_REPEAT_DAYS = 180
PASSWORD_RESET_DAYS = 90


MEDIA_URL = "/media/"

# Celery
CELERY_IMPORTS = ("zango.ai.tasks", "zango.apps.agent_mode.tasks")
CELERY_RESULT_BACKEND = "django-db"
CELERY_RESULT_EXTENDED = True
CELERY_RESULT_EXPIRES = None
CELERY_BEAT_SCHEDULE = {
    "health_check_periodic_task": {
        "task": "zango.apps.tasks.tasks.health_check_periodic_task",
        "schedule": crontab(minute="*/1"),
    },
    "health_check_task": {
        "task": "zango.apps.tasks.tasks.health_check",
        "schedule": crontab(minute="*/1"),
        "enabled": False,
    },
    "celery.backend_cleanup": {
        "task": "celery.backend_cleanup",
        "schedule": crontab(minute="0", hour="4"),
        "enabled": False,
    },
    "update_tool_usage_stats": {
        "task": "zango.ai.update_tool_usage_stats",
        "schedule": crontab(minute="0", hour="2"),
    },
    # Reaps runs whose worker died, and runs stranded because no worker is
    # consuming the agent_mode queue at all.
    "sweep_stuck_agent_runs": {
        "task": "zango.agent_mode.sweep_stuck_agent_runs",
        "schedule": crontab(minute="*/5"),
    },
    # Snapshots are whole-workspace tarballs; without pruning they grow
    # without bound.
    "prune_agent_artifacts": {
        "task": "zango.agent_mode.prune_agent_artifacts",
        "schedule": crontab(minute="30", hour="3"),
    },
}

# Agent Mode runs for minutes at a time. Routing them to a dedicated queue
# keeps them from occupying the default worker alongside the per-minute
# health check and ordinary app tasks.
CELERY_TASK_ROUTES = {
    "zango.agent_mode.agent_run_executor": {"queue": "agent_mode"},
    "zango.agent_mode.agent_requirement_turn": {"queue": "agent_mode"},
    "zango.agent_mode.agent_app_scaffold": {"queue": "agent_mode"},
}

X_FRAME_OPTIONS = "ALLOW"

# Agent Mode over MCP: Zango is its own OAuth 2.1 authorization server
# (django-oauth-toolkit). Tokens it issues are accepted only by the MCP
# endpoint; the other platform APIs keep session and Knox auth.
OAUTH2_PROVIDER = {
    "SCOPES": {
        "apps:read": "See your apps, their build sessions, specs, previews and build status",
        "apps:create": "Create new apps",
        "requirements:write": "Answer questions, upload documents, edit specs and start changes",
        "builds:approve": "Approve specs and start, continue or stop builds",
        "credentials:read": "Read the passwords of an app's test users",
    },
    "DEFAULT_SCOPES": [
        "apps:read",
        "apps:create",
        "requirements:write",
        "builds:approve",
        "credentials:read",
    ],
    "ACCESS_TOKEN_EXPIRE_SECONDS": 3600,
    "REFRESH_TOKEN_EXPIRE_SECONDS": 30 * 24 * 3600,
    "ROTATE_REFRESH_TOKEN": True,
    "AUTHORIZATION_CODE_EXPIRE_SECONDS": 120,
    # PKCE for every public client (Claude registers itself as one).
    "PKCE_REQUIRED": "zango.apps.agent_mode.mcp.oauth.pkce_required",
    "OAUTH2_VALIDATOR_CLASS": "zango.apps.agent_mode.mcp.oauth.McpOAuth2Validator",
    "ALLOWED_REDIRECT_URI_SCHEMES": ["http", "https"],
}

PACKAGE_BUCKET_NAME = "zelthy3-packages"

# Session Security
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
# Platform-default idle timeout (seconds), used when an app/role does not
# override it via Auth Config (session_policy.session_warn_after /
# session_expire_after). Resolution: zango.core.utils.get_app_session_timeout.
# Enforced by zango.middleware.session_security.SessionSecurityMiddleware
# (logout) and surfaced to clients by zango/templates/session_security/all.html
# (legacy apps) and appbuilder's AppInitializeAPI (React apps).
SESSION_SECURITY_WARN_AFTER = 1700
SESSION_SECURITY_EXPIRE_AFTER = 1800

# List of url names that should be ignored by the session security middleware.
# For example the request of history_sidebar is made without user intervention,
# as such it should not be used to update the user’s last activity datetime.
#
# Anything the UI polls on a timer MUST be listed here: a background request
# resets the "last activity" timestamp, so the user can never go idle and the
# warning / auto-logout never fire. celery-status is polled continuously by the
# app panel, which is why the panel never used to time out.
#
# Note: the URL must have a name= in its urlconf for this to work, and
# session_security snapshots this list at import -- a restart is required.
SESSION_SECURITY_PASSIVE_URL_NAMES = [
    "history_sidebar",
    "celery-status",
]

AXES_BEHIND_REVERSE_PROXY = True
AXES_FAILURE_LIMIT = 6
AXES_LOCK_OUT_AT_FAILURE = True
AXES_COOLOFF_TIME = timedelta(seconds=900)

AXES_ENABLED = True
AXES_LOCKOUT_CALLABLE = generate_lockout_response
AXES_LOCKOUT_PARAMETERS = ["ip_address", ["username", "user_agent"]]
AXES_ENABLE_ACCESS_FAILURE_LOG = True
AXES_META_PRECEDENCE_ORDER = (
    "REMOTE_ADDR",
    "HTTP_X_FORWARDED_FOR",
    "HTTP_X_REAL_IP",
)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[%(app_name)s:%(domain_url)s][%(asctime)s] %(levelname)s [%(pathname)s:%(funcName)s:%(lineno)s] %(message)s %(exc_traceback_content)s",
            "datefmt": "%d/%b/%Y %H:%M:%S",
        },
        "console": {
            # `[%(app_name)s:%(domain_url)s]` mirrors the verbose formatter
            # so the tenant prefix the Platform Logs feature relies on is
            # visible locally too — useful while validating that the
            # producer-side capture (middleware / celery hook / loguru)
            # is actually attaching the tenant context.
            "format": "[%(app_name)s:%(domain_url)s] %(levelname)s %(asctime)s "
            "%(name)s.%(funcName)s:%(lineno)s- %(message)s "
        },
    },
    "filters": {
        "tenant_filter": {
            "()": "zango.core.monitoring.log_filter.TenantContextFilter",
        }
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            # Pinned to INFO so DEBUG-level loggers (django.utils.autoreload,
            # django.db.backends in some configs) don't flood stdout once
            # other loggers route here. Loggers can still set their own
            # threshold lower — this just caps what reaches the stream.
            "level": "INFO",
            # Formatter is swapped to "verbose" for staging/prod inside
            # setup_settings() once ENV is known; local stays "console".
            "formatter": "console",
            # The tenant_filter decorates every record with app_name +
            # domain_url so the Platform Logs feature can filter
            # CloudWatch lines by tenant. Safe-by-default — see
            # zango.core.monitoring.log_filter.TenantContextFilter.
            "filters": ["tenant_filter"],
        },
    },
    "loggers": {
        "django.db.backends": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": True,
        },
    },
}

SHOW_PUBLIC_IF_NO_TENANT_FOUND = False
PUBLIC_SCHEMA_URLCONF = "zango.config.urls_public"


AWS_MEDIA_STORAGE_LOCATION = "media"  # Prefix added to all the files uploaded
AWS_STATIC_STORAGE_LOCATION = "static"  # Prefix added to all the files uploaded

TENANT_LIMIT_SET_CALLS = True

ACCOUNT_RATE_LIMITS = {"login_failed": False}
ACCOUNT_LOGIN_BY_CODE_MAX_ATTEMPTS = float("inf")


def setup_settings(settings, BASE_DIR):
    env = environ.Env(
        DEBUG=(bool, True),
        ENV=(str, "dev"),
        SECRET_KEY=(str, ""),
        LANGUAGE_CODE=(str, "en-us"),
        TIME_ZONE=(str, "UTC"),
        USE_I18N=(bool, True),
        USE_TZ=(bool, True),
        REDIS_HOST=(str, "127.0.0.1"),
        REDIS_PORT=(str, "6379"),
        SESSION_SECURITY_WARN_AFTER=(int, 1700),
        SESSION_SECURITY_EXPIRE_AFTER=(int, 1800),
        INTERNAL_IPS=(list, []),
        ALLOWED_HOSTS=(list, ["*"]),
        CORS_ORIGIN_WHITELIST=(
            list,
            ["http://localhost:1443", "http://localhost:8000"],
        ),
        CORS_ALLOWED_ORIGIN_REGEXES=(list, []),
        CORS_ALLOW_ALL_ORIGINS=(bool, False),
        CSRF_TRUSTED_ORIGINS=(list, ["http://localhost:1443", "http://localhost:8000"]),
        AXES_BEHIND_REVERSE_PROXY=(bool, False),
        AXES_FAILURE_LIMIT=(int, 6),
        AXES_LOCK_OUT_AT_FAILURE=(bool, True),
        AXES_COOLOFF_TIME=(int, 900),
        PHONENUMBER_DEFAULT_REGION=(str, "IN"),
        AWS_MEDIA_STORAGE_BUCKET_NAME=(str, ""),
        AWS_STATIC_STORAGE_BUCKET_NAME=(str, ""),
        AWS_ACCESS_KEY_ID=(str, ""),
        AWS_SECRET_ACCESS_KEY=(str, ""),
        AWS_S3_REGION_NAME=(str, ""),
        PACKAGE_REPO_AWS_ACCESS_KEY_ID=(str, ""),
        PACKAGE_REPO_AWS_SECRET_ACCESS_KEY=(str, ""),
        OTEL_IS_ENABLED=(bool, False),
        OTEL_EXPORT_TO_OTLP=(bool, False),
        OTEL_EXPORTER_OTLP_ENDPOINT=(str, "http://localhost:4317"),
        OTEL_EXPORTER_OTLP_HEADERS=(str, ""),
        OTEL_EXPORTER_PROTOCOL=(str, ""),
        OTEL_RESOURCE_NAME=(str, "Zango"),
        OTEL_COLLECTOR=(bool, True),
        GIT_USERNAME=(str, ""),
        GIT_PASSWORD=(str, ""),
        PLATFORM_AUTH_OIDC_ENABLE=(bool, False),
        GOOGLE_OIDC_CLIENT_ID=(str, ""),
        GOOGLE_OIDC_CLIENT_SECRET=(str, ""),
        GOOGLE_OIDC_ENABLE=(bool, False),
        AZURE_OIDC_CLIENT_ID=(str, ""),
        AZURE_OIDC_CLIENT_SECRET=(str, ""),
        AZURE_OIDC_ENABLE=(bool, False),
        FIELD_ENCRYPTION_KEY=(str, ""),
        ZANGO_TOKEN_TTL=(int, 86400),
        PASSWORD_RECOVERY_TOKEN_EXPIRY=(int, 3600 * 2),
        PASSWORD_RECOVERY_TIME_MESSAGE=(str, "2 hours"),
        PASSWORD_RECOVERY_SALT=(str, "recover-password"),
        RECAPTCHA_PUBLIC_KEY=(str, ""),
        RECAPTCHA_PRIVATE_KEY=(str, ""),
        HEALTH_CHECK_URL=(str, ""),
        MEDIA_STORAGE_BACKEND=(str, "django.core.files.storage.FileSystemStorage"),
        STATIC_STORAGE_BACKEND=(
            str,
            "django.contrib.staticfiles.storage.StaticFilesStorage",
        ),
        SECURE_PROXY_SSL_HEADER=(list, []),
        SENTRY_DSN=(str, ""),
        AWS_CLOUDFRONT_DOMAIN=(str, ""),
        # --- Agent Mode -------------------------------------------------
        ANTHROPIC_API_KEY=(str, ""),
        # "api_key" bills the Anthropic API; "subscription" runs the Claude
        # Code CLI on a Claude Pro/Max login (CLAUDE_CODE_OAUTH_TOKEN, from
        # `claude setup-token`). Subscription is for local testing only and
        # is refused unless DEBUG is on.
        AGENT_MODE_AUTH=(str, "api_key"),
        CLAUDE_CODE_OAUTH_TOKEN=(str, ""),
        AGENT_MODE_ENABLED=(bool, False),
        AGENT_MODE_ENSURE_PACKAGES=(bool, True),
        AGENT_MODE_ALLOW_FRONTEND_BUILD=(bool, False),
        AGENT_MODE_MODEL=(str, ""),
        AGENT_MODE_EFFORT=(str, ""),
        AGENT_MODE_MAX_TURNS=(int, 0),
        AGENT_MODE_MAX_RUN_SECONDS=(int, 1800),
        AGENT_MODE_MAX_BUDGET_USD=(float, 25.0),
        AGENT_MODE_ANALYST_BUDGET_USD=(float, 2.0),
        AGENT_MODE_ANALYST_MAX_TURNS=(int, 40),
        AGENT_MODE_PERMISSION_MODE=(str, "acceptEdits"),
        AGENT_MODE_REQUIRE_SUPERADMIN=(bool, True),
        AGENT_MODE_QUEUE=(str, "agent_mode"),
        AGENT_MODE_HOME=(str, ""),
        AGENT_MODE_CLAUDE_BIN=(str, ""),
        # Scheme and port for app URLs built outside a request. Agent Mode
        # runs under Celery, so there is no caller to borrow them from, and a
        # URL without the dev server's port does not answer -- which breaks
        # the mandatory AppBuilder route registration. Only the scheme and
        # port are read; the host is always the tenant's own domain. Deploys
        # that serve on https:443 set this to "https://localhost".
        AGENT_MODE_APP_BASE_URL=(str, "http://localhost:8000"),
        # App Studio builds: where the skill's platform script reaches the
        # App Panel API, and how many times failing checks go back to the agent.
        AGENT_MODE_PLATFORM_URL=(str, "http://localhost:8000"),
        AGENT_MODE_STUDIO_FIX_ROUNDS=(int, 2),
        # Open prototype ("Free design"): the analyst writes a free HTML prototype.
        AGENT_MODE_OPEN_PROTOTYPE=(bool, True),
        # Agent Mode over MCP. Off by default; the OAuth and MCP routes then answer 404.
        AGENT_MODE_MCP_ENABLED=(bool, False),
        # On staging/prod the platform API is internal-IP only. Claude's connectors
        # call from the internet, so the MCP and OAuth routes may be opened up.
        AGENT_MODE_MCP_PUBLIC=(bool, False),
        # The public base URL clients reach (OAuth metadata, preview links).
        # Empty: taken from the request.
        AGENT_MODE_MCP_BASE_URL=(str, ""),
        AGENT_MODE_MCP_PREVIEW_SECONDS=(int, 1800),
        # Redirect hosts a self-registered client may use, besides loopback.
        AGENT_MODE_MCP_REDIRECT_HOSTS=(list, ["claude.ai", "claude.com"]),
        # App domains reachable from outside (a dev tunnel): MCP hands these
        # out instead of the app's own domain, which may only resolve locally.
        AGENT_MODE_MCP_APP_DOMAIN_SUFFIXES=(list, ["trycloudflare.com"]),
        AGENT_MODE_OPEN_FIRST_TURN_SECONDS=(int, 1500),
        AGENT_MODE_ANALYST_PROTO_BUDGET_USD=(float, 15.0),
        AGENT_MODE_STUDIO_LOOK_ROUNDS=(int, 2),
        AGENT_MODE_SNAPSHOT_RETENTION=(int, 5),
        AGENT_MODE_SNAPSHOT_MAX_BYTES=(int, 536870912),
        # Local dev only: a file a finished build touches when it changed
        # models, tasks or settings, so a worker run under
        # `watchmedo auto-restart` reloads the app's new tasks. Relative paths
        # are taken from BASE_DIR. Empty (the default) never touches anything.
        AGENT_MODE_RESTART_SIGNAL_FILE=(str, ""),
    )
    environ.Env.read_env(os.path.join(BASE_DIR.parent, ".env"))

    settings.ENV = env("ENV")

    # --- Agent Mode ------------------------------------------------------
    # Platform-level Anthropic credential. Read here so the availability
    # probe can report it without decrypting the AgentModeSettings row;
    # AgentModeSettings (public schema, encrypted) takes precedence when set.
    settings.ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
    settings.AGENT_MODE_AUTH = env("AGENT_MODE_AUTH").strip().lower()
    settings.CLAUDE_CODE_OAUTH_TOKEN = env("CLAUDE_CODE_OAUTH_TOKEN")
    settings.AGENT_MODE_ENABLED = env("AGENT_MODE_ENABLED")
    settings.AGENT_MODE_ENSURE_PACKAGES = env("AGENT_MODE_ENSURE_PACKAGES")
    settings.AGENT_MODE_ALLOW_FRONTEND_BUILD = env("AGENT_MODE_ALLOW_FRONTEND_BUILD")
    settings.AGENT_MODE_MODEL = env("AGENT_MODE_MODEL")
    settings.AGENT_MODE_EFFORT = env("AGENT_MODE_EFFORT")
    settings.AGENT_MODE_MAX_TURNS = env("AGENT_MODE_MAX_TURNS")
    settings.AGENT_MODE_MAX_RUN_SECONDS = env("AGENT_MODE_MAX_RUN_SECONDS")
    settings.AGENT_MODE_MAX_BUDGET_USD = env("AGENT_MODE_MAX_BUDGET_USD")
    settings.AGENT_MODE_ANALYST_BUDGET_USD = env("AGENT_MODE_ANALYST_BUDGET_USD")
    settings.AGENT_MODE_ANALYST_MAX_TURNS = env("AGENT_MODE_ANALYST_MAX_TURNS")
    settings.AGENT_MODE_PERMISSION_MODE = env("AGENT_MODE_PERMISSION_MODE")
    settings.AGENT_MODE_REQUIRE_SUPERADMIN = env("AGENT_MODE_REQUIRE_SUPERADMIN")
    settings.AGENT_MODE_QUEUE = env("AGENT_MODE_QUEUE")
    settings.AGENT_MODE_HOME = env("AGENT_MODE_HOME") or str(
        BASE_DIR / ".agent_mode" / "home"
    )
    settings.AGENT_MODE_CLAUDE_BIN = env("AGENT_MODE_CLAUDE_BIN")
    settings.AGENT_MODE_APP_BASE_URL = env("AGENT_MODE_APP_BASE_URL")
    settings.AGENT_MODE_PLATFORM_URL = env("AGENT_MODE_PLATFORM_URL")
    settings.AGENT_MODE_STUDIO_FIX_ROUNDS = env("AGENT_MODE_STUDIO_FIX_ROUNDS")
    settings.AGENT_MODE_OPEN_PROTOTYPE = env("AGENT_MODE_OPEN_PROTOTYPE")
    settings.AGENT_MODE_MCP_ENABLED = env("AGENT_MODE_MCP_ENABLED")
    settings.AGENT_MODE_MCP_PUBLIC = env("AGENT_MODE_MCP_PUBLIC")
    settings.AGENT_MODE_MCP_BASE_URL = env("AGENT_MODE_MCP_BASE_URL")
    settings.AGENT_MODE_MCP_PREVIEW_SECONDS = env("AGENT_MODE_MCP_PREVIEW_SECONDS")
    settings.AGENT_MODE_MCP_REDIRECT_HOSTS = env("AGENT_MODE_MCP_REDIRECT_HOSTS")
    settings.AGENT_MODE_MCP_APP_DOMAIN_SUFFIXES = env(
        "AGENT_MODE_MCP_APP_DOMAIN_SUFFIXES"
    )
    settings.AGENT_MODE_OPEN_FIRST_TURN_SECONDS = env(
        "AGENT_MODE_OPEN_FIRST_TURN_SECONDS"
    )
    settings.AGENT_MODE_ANALYST_PROTO_BUDGET_USD = env(
        "AGENT_MODE_ANALYST_PROTO_BUDGET_USD"
    )
    settings.AGENT_MODE_STUDIO_LOOK_ROUNDS = env("AGENT_MODE_STUDIO_LOOK_ROUNDS")
    settings.AGENT_MODE_SNAPSHOT_RETENTION = env("AGENT_MODE_SNAPSHOT_RETENTION")
    settings.AGENT_MODE_SNAPSHOT_MAX_BYTES = env("AGENT_MODE_SNAPSHOT_MAX_BYTES")
    settings.AGENT_MODE_RESTART_SIGNAL_FILE = env("AGENT_MODE_RESTART_SIGNAL_FILE")

    settings.SECRET_KEY = env("SECRET_KEY")
    settings.DEBUG = env("DEBUG")

    settings.ALLOWED_HOSTS = env("ALLOWED_HOSTS")
    project_name = env("PROJECT_NAME")
    settings.PROJECT_NAME = project_name

    settings.WSGI_APPLICATION = f"{project_name}.wsgi.application"

    settings.DATABASES = {
        "default": {
            "ENGINE": "django_tenants.postgresql_backend",
            "NAME": env("POSTGRES_DB"),
            "USER": env("POSTGRES_USER"),
            "PASSWORD": env("POSTGRES_PASSWORD"),
            "HOST": env("POSTGRES_HOST"),
            "PORT": env("POSTGRES_PORT"),
            "ATOMIC_REQUESTS": True,
        }
    }

    settings.REDIS_HOST = env("REDIS_HOST")
    settings.REDIS_PORT = env("REDIS_PORT")
    settings.REDIS_PROTOCOL = "redis"

    redis_url = (
        f"{settings.REDIS_PROTOCOL}://{settings.REDIS_HOST}:{settings.REDIS_PORT}/1"
    )

    settings.REDIS_URL = redis_url
    settings.CELERY_BROKER_URL = redis_url

    settings.CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": redis_url,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
            },
            "TIMEOUT": 300,  # Default timeout is 5 minutes, but adjust as needed
        }
    }

    # Origins are not blanket-allowed. A request is permitted when EITHER the
    # Origin is in the static allow-list below, OR the check_request_enabled
    # receiver in zango.apps.shared.tenancy.signals recognises it as one of the
    # requesting tenant's own registered domains.
    #
    # Local development stays blanket-allow so a dev setup needs no CORS config
    # at all; every other environment uses the tenant-aware check unless
    # CORS_ALLOW_ALL_ORIGINS is explicitly turned on.
    settings.CORS_ALLOW_ALL_ORIGINS = (
        env("CORS_ALLOW_ALL_ORIGINS") or settings.ENV == "dev"
    )
    settings.CORS_ORIGIN_ALLOW_ALL = settings.CORS_ALLOW_ALL_ORIGINS
    settings.CORS_ALLOW_CREDENTIALS = True
    # Static allow-list: platform-level and embed origins that are not tied to a
    # single tenant. Never add "null" here - sandboxed iframes and file:// pages
    # send it, and combined with credentials that reopens the hole.
    settings.CORS_ALLOWED_ORIGINS = env(
        "CORS_ORIGIN_WHITELIST"
    )  # Change according to domain configured
    settings.CORS_ORIGIN_WHITELIST = settings.CORS_ALLOWED_ORIGINS
    settings.CORS_ALLOWED_ORIGIN_REGEXES = env("CORS_ALLOWED_ORIGIN_REGEXES")
    settings.CSRF_TRUSTED_ORIGINS = env(
        "CSRF_TRUSTED_ORIGINS"
    )  # Change according to domain configured

    settings.LANGUAGE_CODE = env("LANGUAGE_CODE")
    settings.TIME_ZONE = env("TIME_ZONE")
    settings.USE_I18N = env("USE_I18N")
    settings.USE_TZ = env("USE_TZ")

    settings.TEMPLATES[0]["DIRS"] = [os.path.join(BASE_DIR, "templates")]

    settings.ROOT_URLCONF = f"{project_name}.urls_tenants"

    settings.PHONENUMBER_DEFAULT_REGION = env("PHONENUMBER_DEFAULT_REGION")

    settings.MEDIA_ROOT = os.path.join(BASE_DIR, "media")

    settings.AWS_ACCESS_KEY_ID = env("AWS_ACCESS_KEY_ID")
    settings.AWS_SECRET_ACCESS_KEY = env("AWS_SECRET_ACCESS_KEY")
    settings.AWS_S3_REGION_NAME = env("AWS_S3_REGION_NAME")

    settings.AWS_MEDIA_STORAGE_BUCKET_NAME = env("AWS_MEDIA_STORAGE_BUCKET_NAME")
    settings.AWS_STATIC_STORAGE_BUCKET_NAME = env("AWS_STATIC_STORAGE_BUCKET_NAME")

    settings.STATIC_ROOT = os.path.join(BASE_DIR, "static")
    settings.STATICFILES_DIRS += [os.path.join(BASE_DIR, "assets")]

    settings.PACKAGE_REPO_AWS_ACCESS_KEY_ID = env("PACKAGE_REPO_AWS_ACCESS_KEY_ID")
    settings.PACKAGE_REPO_AWS_SECRET_ACCESS_KEY = env(
        "PACKAGE_REPO_AWS_SECRET_ACCESS_KEY"
    )

    # Session Security
    settings.SESSION_SECURITY_WARN_AFTER = env("SESSION_SECURITY_WARN_AFTER")
    settings.SESSION_SECURITY_EXPIRE_AFTER = env("SESSION_SECURITY_EXPIRE_AFTER")

    if settings.DEBUG or settings.ENV == "dev":
        # Disable secure cookies in development or debugging environments
        # to simplify troubleshooting and testing.
        settings.SESSION_COOKIE_SECURE = False
        settings.CSRF_COOKIE_SECURE = False

    # INTERNAL_IPS can contain a list of IP addresses or CIDR blocks that are considered internal.
    # Both individual IP addresses and CIDR notation (e.g., '192.168.1.1' or '192.168.1.0/24') can be provided.
    settings.INTERNAL_IPS = env("INTERNAL_IPS")

    settings.AXES_BEHIND_REVERSE_PROXY = env("AXES_BEHIND_REVERSE_PROXY")
    settings.AXES_FAILURE_LIMIT = env("AXES_FAILURE_LIMIT")
    settings.AXES_LOCK_OUT_AT_FAILURE = env("AXES_LOCK_OUT_AT_FAILURE")
    settings.AXES_COOLOFF_TIME = timedelta(seconds=env("AXES_COOLOFF_TIME"))

    settings.REST_KNOX = {
        "TOKEN_TTL": None
        if env("ZANGO_TOKEN_TTL") == 0
        else timedelta(seconds=env("ZANGO_TOKEN_TTL")),
        "AUTH_HEADER_PREFIX": "Bearer",
    }

    settings.STORAGES = {
        "default": {"BACKEND": env("MEDIA_STORAGE_BACKEND")},
        "staticfiles": {"BACKEND": env("STATIC_STORAGE_BACKEND")},
    }

    log_folder = os.path.join(BASE_DIR, "log")
    log_file = os.path.join(log_folder, "zango.log")

    # Check if the log folder exists, if not, create it
    if not os.path.exists(log_folder):
        os.makedirs(log_folder)

    # Check if the log file exists, if not, create it
    if not os.path.exists(log_file):
        with open(log_file, "a"):
            pass  # Create an empty file

    settings.LOGGING["handlers"]["file"] = {
        "level": "INFO",
        "class": "logging.handlers.RotatingFileHandler",
        "filename": log_file,
        "maxBytes": 1024 * 1024 * 5,  # 5 MB
        "formatter": "verbose",  # Use the custom formatter
        "filters": ["tenant_filter"],
    }
    settings.LOGGING["loggers"]["django"] = {
        # `console` ships to stdout → ECS awslogs driver → CloudWatch with
        # the verbose formatter (set below for staging/prod); `file` keeps
        # the rotating on-disk copy.
        "handlers": ["file", "console"],
        "level": "DEBUG",
        # propagate=False so django.* records aren't ALSO processed by the
        # root logger below — that would double-write every Django line.
        "propagate": False,
    }

    # Catch every other logger that doesn't have an explicit entry —
    # workspace code, `zango.apps.*`, third-party libs. Otherwise these
    # fall through to Python's `lastResort` handler which strips levels
    # and the tenant prefix.
    settings.LOGGING["root"] = {
        "handlers": ["file", "console"],
        "level": "INFO",
    }

    # Mute the noisy third-party libs that would otherwise drown CloudWatch
    # in DEBUG at INFO root level. Empty handlers + propagate keeps them
    # routed up to root once their level threshold is met.
    for _noisy in ("botocore", "urllib3", "s3transfer", "boto3"):
        settings.LOGGING["loggers"][_noisy] = {
            "level": "WARNING",
            "handlers": [],
            "propagate": True,
        }

    # Platform Logs producer-side fix: switch the console handler to the
    # `verbose` formatter on staging/prod so each line emitted to ECS
    # stdout (and thence to CloudWatch) carries `[<schema>:<domain>]`.
    # The Platform Logs CloudWatch connector relies on that prefix to
    # filter lines per-tenant. Local dev keeps the shorter `console`
    # formatter so terminal output stays readable.
    if str(settings.ENV).lower() in {"staging", "prod", "production"}:
        settings.LOGGING["handlers"]["console"]["formatter"] = "verbose"

    # OTEL Settings
    settings.OTEL_IS_ENABLED = env("OTEL_IS_ENABLED")
    settings.OTEL_EXPORT_TO_OTLP = env("OTEL_EXPORT_TO_OTLP")
    settings.OTEL_EXPORTER_OTLP_ENDPOINT = env("OTEL_EXPORTER_OTLP_ENDPOINT")
    settings.OTEL_EXPORTER_OTLP_HEADERS = env("OTEL_EXPORTER_OTLP_HEADERS")
    settings.OTEL_EXPORTER_PROTOCOL = env("OTEL_EXPORTER_PROTOCOL")
    settings.OTEL_RESOURCE_NAME = env("OTEL_RESOURCE_NAME")
    settings.OTEL_COLLECTOR = env("OTEL_COLLECTOR")

    if settings.OTEL_IS_ENABLED:
        MIDDLEWARE.append("zango.middleware.telemetry.OtelZangoContextMiddleware")

    # Git Settings
    settings.GIT_USERNAME = env("GIT_USERNAME")
    settings.GIT_PASSWORD = env("GIT_PASSWORD")

    settings.PLATFORM_AUTH_OIDC_ENABLE = env("PLATFORM_AUTH_OIDC_ENABLE")
    settings.GOOGLE_OIDC_CLIENT_ID = env("GOOGLE_OIDC_CLIENT_ID")
    settings.GOOGLE_OIDC_CLIENT_SECRET = env("GOOGLE_OIDC_CLIENT_SECRET")
    settings.GOOGLE_OIDC_ENABLE = env("GOOGLE_OIDC_ENABLE")
    settings.AZURE_OIDC_CLIENT_ID = env("AZURE_OIDC_CLIENT_ID")
    settings.AZURE_OIDC_CLIENT_SECRET = env("AZURE_OIDC_CLIENT_SECRET")
    settings.AZURE_OIDC_ENABLE = env("AZURE_OIDC_ENABLE")

    settings.FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY")

    settings.PASSWORD_RECOVERY_TOKEN_EXPIRY = env("PASSWORD_RECOVERY_TOKEN_EXPIRY")
    settings.PASSWORD_RECOVERY_TIME_MESSAGE = env("PASSWORD_RECOVERY_TIME_MESSAGE")
    settings.PASSWORD_RECOVERY_SALT = env("PASSWORD_RECOVERY_SALT")

    settings.RECAPTCHA_PUBLIC_KEY = env("RECAPTCHA_PUBLIC_KEY")
    settings.RECAPTCHA_PRIVATE_KEY = env("RECAPTCHA_PRIVATE_KEY")

    settings.HEALTH_CHECK_URL = env("HEALTH_CHECK_URL")

    settings.SECURE_PROXY_SSL_HEADER = tuple(env("SECURE_PROXY_SSL_HEADER"))
    settings.SENTRY_DSN = env("SENTRY_DSN")

    if settings.SENTRY_DSN:
        import sentry_sdk

        sentry_sdk.init(
            dsn=settings.SENTRY_DSN,
            enable_tracing=True,
        )

    if settings.HEALTH_CHECK_URL:
        CELERY_BEAT_SCHEDULE["health_check_task"]["enabled"] = True

    settings.HEADLESS_ONLY = True

    settings.ACCOUNT_RATE_LIMITS = {"login_failed": False}

    settings.AWS_CLOUDFRONT_DOMAIN = env("AWS_CLOUDFRONT_DOMAIN")

    settings_result = {"env": env}

    return settings_result
