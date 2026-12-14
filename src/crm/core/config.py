"""Typed application settings, read from the environment (and a local `.env` in development).

This is the only module that may read environment variables (ruff `banned-api` enforces it).
Validation errors name the variable but never print its value.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["development", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LogFormat = Literal["json", "console"]

SESSION_SECRET_MIN_BYTES = 32
# The dummy value in .env.example; never acceptable in production.
_PLACEHOLDER_PREFIX = "replace-me"


class ConfigError(RuntimeError):
    """Raised when settings are missing or invalid. The message never contains values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        # `MICROSOFT_CLIENT_ID=` (empty, as in .env.example) means "not set".
        env_ignore_empty=True,
        frozen=True,
    )

    app_env: AppEnv
    app_base_url: str
    database_url: SecretStr
    # Upper bound of the API's connection pool; the worker uses at most WORKER_POOL_MAX_SIZE
    # of it. Both stay well below crm_app's CONNECTION LIMIT 30 (deploy/postgres/hardening.sql).
    database_pool_max_size: int = Field(default=8, ge=1, le=25)
    # Schema-owner role, used only by `crm db-migrate`; the API and worker never need it.
    migration_database_url: SecretStr | None = None
    redis_url: SecretStr
    session_secret: SecretStr

    microsoft_client_id: str | None = None
    microsoft_client_secret: SecretStr | None = None
    microsoft_authority: str = "https://login.microsoftonline.com/common"

    # Sign in with Google (#124): an OAuth client in the Google Cloud console, sign-in
    # scopes only (`openid email profile`, docs/adr/0004-gmail-scopes.md). Unset: no
    # "Logga in med Google" button.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # "Anslut Gmail" (#125): the same OAuth client, with the restricted read-only scope
    # `gmail.metadata` (headers and labels, no bodies, cannot send). Off until the owner
    # has added the scope to the consent screen and chosen a verification path
    # (docs/adr/0004-gmail-scopes.md, docs/email/gmail.md).
    gmail_sync_enabled: bool = False

    # The Claude connector (#391, docs/integrations/claude-connector.md): the only redirect
    # URIs an MCP client may register and be sent back to, comma-separated. The default is
    # Claude's own OAuth callbacks (claude.ai, and claude.com where Anthropic says it may
    # move). In development, loopback URIs (http://127.0.0.1:*, http://localhost:*) are
    # allowed as well, for local test clients.
    mcp_allowed_redirect_uris: str = (
        "https://claude.ai/api/mcp/auth_callback,https://claude.com/api/mcp/auth_callback"
    )

    # Fortnox (#129): the CRM's own integration in the Fortnox Developer Portal, never
    # shared with another Älgamo product. Read-only use, Älgamo's organization only.
    fortnox_client_id: str | None = None
    fortnox_client_secret: SecretStr | None = None

    # Public privacy notice, quoted in the message members give their IT department
    # (#71); the line is left out while this is unset.
    privacy_policy_url: str | None = None

    # Comma-separated Fernet keys, newest first.
    token_encryption_keys: SecretStr | None = None

    # Key of the GDPR suppression list (#116): the addresses of erased people are stored
    # only as HMACs keyed from it, per organization. Optional: without it the app runs
    # and only permanent erasure is refused in staging and production (#116).
    # Rotating it means re-hashing every suppression (docs/security/gdpr.md).
    gdpr_suppression_key: SecretStr | None = None
    # Where each erasure appends one line (ids and hashes, no PII), outside the database,
    # so a restore from backup can replay it. Uploaded by every backup run (#110).
    gdpr_journal_dir: Path = Path("/var/lib/crm/gdpr-journal")
    # Uploaded files (#122: the quote's PDF), encrypted, outside the web root; writable by
    # the app only (0700) and readable by crm-backup through an ACL (provision.sh).
    crm_files_dir: Path = Path("/var/lib/crm/files")

    # ESP webhooks (#142): comma-separated networks (CIDR) the ESP posts from, e.g. Brevo's
    # published ranges. Empty: any address, the bearer token alone authenticates.
    esp_webhook_allowed_networks: str = ""

    enable_test_login: bool = False
    # Staging only: nginx adds it as X-CRM-Staging-Gate to every request that passed basic
    # auth (/etc/nginx/crm-staging-gate.conf, written by provision.sh). Test login refuses
    # a request without it, so a process on the host cannot skip basic auth by calling
    # 127.0.0.1 directly. Unset on staging: test login refuses everything.
    staging_gate_secret: SecretStr | None = None
    # Comma-separated users.id UUIDs of the platform admins (#17): may create
    # organizations, nothing more. Ids, never emails (docs/secrets.md).
    platform_admin_user_ids: str = ""
    production_db_name: str = "crm"
    # Password of the users `crm db-seed` creates. Required in staging; development and
    # test fall back to the documented dev value (docs/seeding.md).
    seed_user_password: SecretStr | None = None

    # Overrides of the rate limit defaults per bucket (#109), JSON:
    # {"export": {"limit": 20, "window_seconds": 3600}}. Buckets: crm.security.ratelimit.
    rate_limits: dict[str, dict[str, int]] = Field(default_factory=dict)

    # "fake": an in-memory mailbox with fictional mail for development and tests (#67);
    # refused in production. "real": the registered providers (Outlook from #69).
    mail_provider_mode: Literal["real", "fake"] = "real"

    # Open Outlook drafts through the compose deeplink instead of the draft's webLink
    # (#75, docs/email/owa-links.md). Off until the deeplink is verified by hand.
    mail_owa_compose_deeplink: bool = False

    # IMAP mailboxes (#126), development and tests only (both refused in production):
    # connect to a host on a private or loopback address (the local GreenMail server), and
    # trust this PEM certificate instead of the public CAs. The chain is still verified;
    # the host name is not, because a self-signed test certificate has none.
    imap_allow_private_hosts: bool = False
    imap_pinned_cert_file: Path | None = None

    # Utskick (#144): the least time between two batch drafts in one mailbox, in seconds.
    outreach_pace_seconds: float = Field(default=1.0, ge=0.0, le=60.0)

    # External heartbeat URLs per scheduled job (#105), JSON:
    # {"heartbeat": "https://...", "mail_sync": "https://..."}. Treat as confidential.
    heartbeat_urls: dict[str, str] = Field(default_factory=dict)

    log_level: LogLevel = "INFO"
    log_format: LogFormat = "json"

    @field_validator("app_base_url")
    @classmethod
    def _base_url_scheme(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("must start with http:// or https://")
        return value.rstrip("/")

    @field_validator("platform_admin_user_ids")
    @classmethod
    def _platform_admin_ids(cls, value: str) -> str:
        for position, item in enumerate(
            (part.strip() for part in value.split(",") if part.strip()), start=1
        ):
            try:
                UUID(item)
            except ValueError:
                raise ValueError(f"entry {position} is not a user id (UUID)") from None
        return value

    @field_validator("mcp_allowed_redirect_uris")
    @classmethod
    def _mcp_redirect_uris(cls, value: str) -> str:
        for position, item in enumerate(
            (part.strip() for part in value.split(",") if part.strip()), start=1
        ):
            if not item.startswith("https://") or "#" in item or "*" in item:
                raise ValueError(f"entry {position} must be an exact https:// URL")
        return value

    @field_validator("session_secret")
    @classmethod
    def _session_secret_length(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode()) < SESSION_SECRET_MIN_BYTES:
            raise ValueError(f"must be at least {SESSION_SECRET_MIN_BYTES} bytes")
        return value

    @field_validator("rate_limits")
    @classmethod
    def _rate_limits(cls, value: dict[str, dict[str, int]]) -> dict[str, dict[str, int]]:
        from crm.security.ratelimit import DEFAULTS

        for bucket, override in value.items():
            if bucket not in DEFAULTS:
                raise ValueError(f"unknown bucket {bucket!r}")
            unknown = set(override) - {"limit", "window_seconds"}
            if unknown:
                raise ValueError(f"{bucket}: unknown keys {sorted(unknown)}")
            if any(not isinstance(v, int) or v < 1 for v in override.values()):
                raise ValueError(f"{bucket}: limit and window_seconds must be positive integers")
        return value

    @field_validator("token_encryption_keys")
    @classmethod
    def _fernet_keys(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        keys = [k.strip() for k in value.get_secret_value().split(",")]
        if not any(keys):
            return None
        for position, key in enumerate(keys, start=1):
            try:
                Fernet(key)
            except (ValueError, TypeError):
                raise ValueError(f"entry {position} is not a valid Fernet key") from None
        return value

    @model_validator(mode="after")
    def _cross_field_rules(self) -> "Settings":
        if self.log_format == "console" and self.app_env != "development":
            raise ValueError("LOG_FORMAT=console is only allowed when APP_ENV=development")
        key = self.gdpr_suppression_key
        if key is not None and len(key.get_secret_value()) < 32:
            raise ValueError("GDPR_SUPPRESSION_KEY must be at least 32 characters when set")
        if self.app_env == "production":
            if self.enable_test_login:
                raise ValueError("ENABLE_TEST_LOGIN must be false when APP_ENV=production")
            if self.mail_provider_mode == "fake":
                raise ValueError("MAIL_PROVIDER_MODE=fake is not allowed when APP_ENV=production")
            if self.imap_allow_private_hosts:
                raise ValueError("IMAP_ALLOW_PRIVATE_HOSTS must be false when APP_ENV=production")
            if self.imap_pinned_cert_file is not None:
                raise ValueError("IMAP_PINNED_CERT_FILE must be unset when APP_ENV=production")
            if not self.app_base_url.startswith("https://"):
                raise ValueError("APP_BASE_URL must use https:// when APP_ENV=production")
            if self.session_secret.get_secret_value().startswith(_PLACEHOLDER_PREFIX):
                raise ValueError(
                    "SESSION_SECRET must not be the .env.example placeholder in production"
                )
        return self

    @property
    def platform_admin_ids(self) -> frozenset[UUID]:
        return frozenset(
            UUID(part.strip()) for part in self.platform_admin_user_ids.split(",") if part.strip()
        )

    @property
    def mcp_redirect_uris(self) -> frozenset[str]:
        return frozenset(
            part.strip() for part in self.mcp_allowed_redirect_uris.split(",") if part.strip()
        )

    @property
    def fernet_keys(self) -> list[str]:
        """Token encryption keys, newest first (empty when not configured)."""
        if self.token_encryption_keys is None:
            return []
        return [
            k.strip() for k in self.token_encryption_keys.get_secret_value().split(",") if k.strip()
        ]


def _describe(error: ValidationError) -> str:
    lines = []
    for item in error.errors(include_input=False, include_url=False):
        variable = ".".join(str(part) for part in item["loc"]).upper()
        message = item["msg"].removeprefix("Value error, ")
        lines.append(f"  - {variable}: {message}" if variable else f"  - {message}")
    return "Invalid configuration:\n" + "\n".join(lines)


def load_settings(env_file: str | None = ".env") -> Settings:
    """Build settings from the environment, raising ConfigError without leaking values."""
    try:
        return Settings(_env_file=env_file)  # type: ignore[call-arg]
    except ValidationError as error:
        raise ConfigError(_describe(error)) from None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    # Honour model_config["env_file"], which the test suite sets to None so tests never
    # read a developer's local .env.
    env_file = Settings.model_config.get("env_file")
    return load_settings(env_file=env_file if isinstance(env_file, str) else None)
