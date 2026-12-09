from functools import lru_cache
from typing import Annotated, ClassVar

from pydantic import AfterValidator, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.web_origins import require_https_origin


class Settings(BaseSettings):
    _DEVELOPMENT_ATTACHMENT_CURSOR_SECRET: ClassVar[str] = "chat-reader-local-cursor-v1"
    _PRODUCTION_SECRET_PLACEHOLDERS: ClassVar[set[str]] = {
        "change-me",
        "changeme",
        "placeholder",
        "replace-me",
        "replace-with-a-production-secret",
    }

    app_name: str = Field(default="chat-reader", alias="APP_NAME")
    # Private beta only: exact Chrome/Edge application IDs, never wildcards.
    reader_extension_ids: list[str] = Field(default_factory=list, alias="READER_EXTENSION_IDS")
    reader_extension_capture: bool = Field(default=True, alias="READER_EXTENSION_CAPTURE")
    reader_extension_release_enabled: bool = Field(default=True, alias="READER_EXTENSION_RELEASE_ENABLED")

    @field_validator("reader_extension_ids", mode="before")
    @classmethod
    def _fixed_extension_ids(cls, ids: list[str] | str) -> list[str]:
        import re
        if isinstance(ids, str):
            ids = [i.strip() for i in ids.split(",") if i.strip()]
        if len(ids) > 8 or any(re.fullmatch("[a-p]{32}", value) is None for value in ids):
            raise ValueError("Expected registered Chromium extension IDs.")
        return list(dict.fromkeys(ids))
    app_env: str = Field(default="development", alias="APP_ENV")
    database_url: str = Field(
        default="postgresql+psycopg://chat_reader:chat_reader@localhost:5432/chat_reader",
        alias="DATABASE_URL",
    )
    cors_origins: list[str] = Field(
        default=["http://localhost:3000", "http://localhost:3001"],
        alias="CORS_ORIGINS",
    )
    # All user upload entry points share this cap. Heavy parsing still passes
    # through the memory-aware admission gate before bytes are materialized.
    max_import_file_size_mb: int = Field(default=500, alias="MAX_IMPORT_FILE_SIZE_MB", ge=1, le=10240)
    import_gateway_file_limit_mb: int = Field(default=500, alias="IMPORT_GATEWAY_FILE_LIMIT_MB", ge=1, le=10240)
    max_attachment_file_size_mb: int = Field(default=1024, alias="MAX_ATTACHMENT_FILE_SIZE_MB", ge=1, le=10240)
    max_adaptive_import_total_mb: int = Field(default=512, alias="MAX_ADAPTIVE_IMPORT_TOTAL_MB")
    upload_heavy_threshold_mb: int = Field(default=10, alias="UPLOAD_HEAVY_THRESHOLD_MB", ge=1, le=100)
    upload_max_active_analysis: int = Field(default=1, alias="UPLOAD_MAX_ACTIVE_ANALYSIS", ge=1, le=16)
    upload_queue_max_size: int = Field(default=8, alias="UPLOAD_QUEUE_MAX_SIZE", ge=1, le=100)
    upload_memory_reserve_mb: int = Field(default=512, alias="UPLOAD_MEMORY_RESERVE_MB", ge=64)
    import_small_zip_enabled: bool = Field(default=True, alias="IMPORT_SMALL_ZIP_ENABLED")
    import_bounded_zip_enabled: bool = Field(default=True, alias="IMPORT_BOUNDED_ZIP_ENABLED")
    # Starlette creates one spooled file per multipart part before a route
    # receives control. Keep the in-memory portion small so a large batch of
    # individually-small files cannot bypass the analysis admission gate.
    multipart_spool_max_size_kb: int = Field(default=64, alias="MULTIPART_SPOOL_MAX_SIZE_KB", ge=64, le=1024)
    # JSON decoding and normalization can expand source bytes substantially.
    # Admission reserves this estimated working set in addition to the fixed
    # headroom; it is a safety heuristic, not a hard parser memory limit.
    upload_analysis_memory_factor: int = Field(default=32, alias="UPLOAD_ANALYSIS_MEMORY_FACTOR", ge=1, le=64)
    upload_queue_wait_seconds: int = Field(default=120, alias="UPLOAD_QUEUE_WAIT_SECONDS", ge=1, le=600)
    import_storage_dir: str = Field(
        default="storage/imports",
        alias="IMPORT_STORAGE_DIR",
    )
    export_storage_dir: str = Field(
        default="storage/exports",
        alias="EXPORT_STORAGE_DIR",
    )
    offline_storage_dir: str = Field(
        default="storage/offline",
        alias="OFFLINE_STORAGE_DIR",
    )
    asset_storage_dir: str = Field(default="storage/assets", alias="ASSET_STORAGE_DIR")
    asset_storage_backend: str = Field(default="local", alias="ASSET_STORAGE_BACKEND")
    asset_s3_bucket: str | None = Field(default=None, alias="ASSET_S3_BUCKET")
    asset_s3_endpoint_url: str | None = Field(default=None, alias="ASSET_S3_ENDPOINT_URL")
    asset_s3_region: str | None = Field(default=None, alias="ASSET_S3_REGION")
    asset_s3_prefix: str = Field(default="attachments", alias="ASSET_S3_PREFIX")
    attachment_scanner: str = Field(default="disabled", alias="ATTACHMENT_SCANNER")
    allow_unscanned_attachments: bool = Field(default=True, alias="ALLOW_UNSCANNED_ATTACHMENTS")
    asset_scan_required: bool = Field(default=False, alias="ASSET_SCAN_REQUIRED")
    clamav_host: str = Field(default="127.0.0.1", alias="CLAMAV_HOST")
    clamav_port: int = Field(default=3310, alias="CLAMAV_PORT")
    clamav_timeout_seconds: float = Field(default=30.0, alias="CLAMAV_TIMEOUT_SECONDS")
    remote_scanner_url: str | None = Field(default=None, alias="REMOTE_SCANNER_URL")
    remote_scanner_token: str | None = Field(default=None, alias="REMOTE_SCANNER_TOKEN")
    remote_scanner_timeout_seconds: float = Field(default=60.0, alias="REMOTE_SCANNER_TIMEOUT_SECONDS")
    attachment_upload_enabled: bool = Field(default=True, alias="ATTACHMENT_UPLOAD_ENABLED")
    attachment_upload_ttl_hours: int = Field(default=24, alias="ATTACHMENT_UPLOAD_TTL_HOURS")
    complex_attachment_preview_enabled: bool = Field(default=False, alias="COMPLEX_ATTACHMENT_PREVIEW_ENABLED")
    attachment_preview_origin: str | None = Field(default=None, alias="ATTACHMENT_PREVIEW_ORIGIN")
    attachment_cursor_secret: str = Field(default=_DEVELOPMENT_ATTACHMENT_CURSOR_SECRET, alias="ATTACHMENT_CURSOR_SECRET")
    bundle_max_compressed_bytes: int = Field(default=512 * 1024 * 1024, alias="BUNDLE_MAX_COMPRESSED_BYTES")
    bundle_max_expanded_bytes: int = Field(default=2 * 1024 * 1024 * 1024, alias="BUNDLE_MAX_EXPANDED_BYTES")
    bundle_max_object_bytes: int = Field(default=256 * 1024 * 1024, alias="BUNDLE_MAX_OBJECT_BYTES")
    bundle_max_entries: int = Field(default=5_000, alias="BUNDLE_MAX_ENTRIES")
    bundle_max_objects: int = Field(default=2_000, alias="BUNDLE_MAX_OBJECTS")
    bundle_max_compression_ratio: int = Field(default=100, alias="BUNDLE_MAX_COMPRESSION_RATIO")
    bundle_max_path_depth: int = Field(default=4, alias="BUNDLE_MAX_PATH_DEPTH")
    public_web_base_url: str = Field(default="http://localhost:3000", alias="PUBLIC_WEB_BASE_URL")
    public_web_origin_aliases: tuple[Annotated[str, AfterValidator(require_https_origin)], ...] = Field(
        default=(), alias="PUBLIC_WEB_ORIGIN_ALIASES",
    )
    import_commit_inline: bool = Field(default=False, alias="IMPORT_COMMIT_INLINE")
    import_worker_poll_seconds: float = Field(default=1.0, alias="IMPORT_WORKER_POLL_SECONDS")
    import_stale_after_seconds: int = Field(default=300, alias="IMPORT_STALE_AFTER_SECONDS")
    task_terminal_result_retention_seconds: int = Field(
        default=600,
        alias="TASK_TERMINAL_RESULT_RETENTION_SECONDS",
        ge=60,
        le=24 * 60 * 60,
    )
    worker_heartbeat_interval_seconds: float = Field(default=30.0, alias="WORKER_HEARTBEAT_INTERVAL_SECONDS", ge=1)
    worker_heartbeat_stale_after_seconds: int = Field(default=120, alias="WORKER_HEARTBEAT_STALE_AFTER_SECONDS", ge=3)
    import_draft_ttl_hours: int = Field(default=24, alias="IMPORT_DRAFT_TTL_HOURS")
    enable_internal_diagnostics: bool = Field(default=False, alias="ENABLE_INTERNAL_DIAGNOSTICS")
    auth_enabled: bool = Field(default=False, alias="AUTH_ENABLED")
    auth_session_secret: SecretStr | None = Field(default=None, alias="AUTH_SESSION_SECRET")
    auth_cookie_secure: bool = Field(default=False, alias="AUTH_COOKIE_SECURE")
    auth_registration_mode: str = Field(default="CLOSED", alias="AUTH_REGISTRATION_MODE")
    smtp_host: str | None = Field(default=None, alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT", ge=1, le=65535)
    smtp_username: str | None = Field(default=None, alias="SMTP_USERNAME")
    smtp_password: SecretStr | None = Field(default=None, alias="SMTP_PASSWORD")
    smtp_from_address: str | None = Field(default=None, alias="SMTP_FROM_ADDRESS")
    smtp_starttls: bool = Field(default=True, alias="SMTP_STARTTLS")
    auth_activity_touch_interval_seconds: int = Field(
        default=600, alias="AUTH_ACTIVITY_TOUCH_INTERVAL_SECONDS", ge=300, le=900
    )
    auth_inactivity_timeout_seconds: int = Field(
        default=48 * 60 * 60, alias="AUTH_INACTIVITY_TIMEOUT_SECONDS", ge=60
    )
    artifact_cleanup_grace_hours: int = Field(default=24, alias="ARTIFACT_CLEANUP_GRACE_HOURS", ge=1)
    canjson_max_line_bytes: int = Field(default=32 * 1024 * 1024, alias="CANJSON_MAX_LINE_BYTES")
    canjson_max_messages: int = Field(default=100_000, alias="CANJSON_MAX_MESSAGES")
    canjson_max_json_depth: int = Field(default=64, alias="CANJSON_MAX_JSON_DEPTH")
    canjson_max_compression_ratio: int = Field(default=200, alias="CANJSON_MAX_COMPRESSION_RATIO")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        enable_decoding=False,
        extra="ignore",
        populate_by_name=True,
    )

    @field_validator("public_web_origin_aliases", mode="before")
    @classmethod
    def parse_web_origin_aliases(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip(" \t") for item in value.split(",")] if value.strip(" \t") else ()
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @model_validator(mode="after")
    def reject_unsafe_production_security_configuration(self) -> "Settings":
        if self.auth_registration_mode not in {"CLOSED", "INVITE_ONLY", "OPEN"}:
            raise ValueError("AUTH_REGISTRATION_MODE must be CLOSED, INVITE_ONLY, or OPEN.")
        if self.worker_heartbeat_stale_after_seconds < self.worker_heartbeat_interval_seconds * 3:
            raise ValueError(
                "WORKER_HEARTBEAT_STALE_AFTER_SECONDS must allow at least three heartbeat intervals."
            )
        if self.app_env.strip().casefold() not in {"production", "prod"}:
            return self

        secret = self.attachment_cursor_secret.strip()
        if (
            not secret
            or secret == self._DEVELOPMENT_ATTACHMENT_CURSOR_SECRET
            or secret.casefold() in self._PRODUCTION_SECRET_PLACEHOLDERS
        ):
            raise ValueError(
                "Refusing to start in production with a missing, default, or placeholder attachment cursor secret. "
                "Configure ATTACHMENT_CURSOR_SECRET with a production-specific value."
            )
        if not self.auth_enabled:
            raise ValueError("Refusing to start in production with AUTH_ENABLED disabled.")
        auth_secret = self.auth_session_secret.get_secret_value().strip() if self.auth_session_secret else ""
        if len(auth_secret) < 32 or auth_secret.casefold() in self._PRODUCTION_SECRET_PLACEHOLDERS:
            raise ValueError(
                "Refusing to start in production with a missing, short, or placeholder AUTH_SESSION_SECRET."
            )
        if not self.auth_cookie_secure:
            raise ValueError("Refusing to start in production without a Secure authentication cookie.")
        if self.auth_inactivity_timeout_seconds != 48 * 60 * 60:
            raise ValueError("Production AUTH_INACTIVITY_TIMEOUT_SECONDS must be exactly 48 hours.")
        return self

    def auth_secret_value(self) -> str:
        return self.auth_session_secret.get_secret_value() if self.auth_session_secret else ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
