from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def load_env_file(path: Path = Path(".env"), *, override: bool = False) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip("\"'")
        if override:
            os.environ[key] = value
        else:
            os.environ.setdefault(key, value)


load_env_file()


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    app_name: str = "TDL Console"
    app_version: str
    environment: str
    database_url: str
    redis_url: str
    base_dir: Path
    sessions_dir: Path
    exports_dir: Path
    downloads_dir: Path
    logs_dir: Path
    tdl_binary: str
    tdl_namespace: str
    command_timeout_seconds: int
    webhook_url: str
    webhook_secret: str
    authentik_enabled: bool
    authentik_issuer: str
    authentik_audience: str
    authentik_jwks_url: str
    authentik_admin_group: str
    trusted_hosts: list[str]
    enable_docs: bool

    def __init__(self) -> None:
        self.app_version = os.getenv("APP_VERSION", "1.0.0")
        self.environment = os.getenv("APP_ENV", "development")
        self.base_dir = Path(os.getenv("DATA_DIR", "./data")).resolve()
        self.sessions_dir = Path(
            os.getenv("TDL_SESSIONS_DIR", self.base_dir / "sessions")
        ).resolve()
        self.exports_dir = Path(os.getenv("EXPORTS_DIR", self.base_dir / "exports")).resolve()
        self.downloads_dir = Path(os.getenv("DOWNLOADS_DIR", self.base_dir / "downloads")).resolve()
        self.logs_dir = Path(os.getenv("LOGS_DIR", self.base_dir / "logs")).resolve()
        try:
            database_url = make_url(os.getenv("DATABASE_URL", ""))
            if database_url.drivername not in {"postgresql", "postgresql+psycopg"} or not database_url.database:
                raise ValueError
        except (ArgumentError, ValueError):
            raise RuntimeError(
                "DATABASE_URL must name a PostgreSQL database: "
                "postgresql+psycopg://user:password@host/database. SQLite is no longer supported."
            ) from None
        self.database_url = database_url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
        self.rq_queue_name = os.getenv(
            "RQ_QUEUE_NAME", "" if self.environment == "production" else "telegram-downloads"
        ).strip()
        if not self.rq_queue_name:
            raise RuntimeError("RQ_QUEUE_NAME must not be empty")
        self.redis_url = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
        self.auth_rate_limit_prefix = "tdl:auth:login"
        self.auth_rotation_prefix = "tdl:auth:rotation"
        self.jwt_private_key_file = Path(os.getenv("JWT_PRIVATE_KEY_FILE", self.base_dir / "keys" / "jwt-private.pem")).resolve()
        self.jwt_public_key_file = Path(os.getenv("JWT_PUBLIC_KEY_FILE", self.base_dir / "keys" / "jwt-public.pem")).resolve()
        self.tdl_binary = os.getenv("TDL_BINARY", "tdl")
        self.tdl_namespace = os.getenv("TDL_NAMESPACE", "default")
        self.command_timeout_seconds = int(os.getenv("COMMAND_TIMEOUT_SECONDS", "7200"))
        self.download_batch_size = max(1, int(os.getenv("DOWNLOAD_BATCH_SIZE", "100")))
        self.download_idle_timeout_seconds = max(
            1, int(os.getenv("DOWNLOAD_IDLE_TIMEOUT_SECONDS", "600"))
        )
        self.export_batch_size = max(1, int(os.getenv("EXPORT_BATCH_SIZE", "5000")))
        self.webhook_url = os.getenv("WEBHOOK_URL", "").strip()
        self.webhook_secret = os.getenv("WEBHOOK_SECRET", "").strip()
        authentik_enabled = os.getenv("AUTHENTIK_ENABLED", "false").strip().lower()
        if authentik_enabled not in {"true", "false"}:
            raise RuntimeError("AUTHENTIK_ENABLED must be true or false")
        self.authentik_enabled = authentik_enabled == "true"
        self.authentik_issuer = os.getenv("AUTHENTIK_ISSUER", "").strip()
        self.authentik_audience = os.getenv("AUTHENTIK_AUDIENCE", "").strip()
        self.authentik_jwks_url = os.getenv("AUTHENTIK_JWKS_URL", "").strip()
        if not self.authentik_jwks_url and self.authentik_issuer:
            self.authentik_jwks_url = f"{self.authentik_issuer.rstrip('/')}/jwks/"
        self.authentik_admin_group = os.getenv("AUTHENTIK_ADMIN_GROUP", "").strip()
        self.trusted_hosts = [
            host.strip() for host in os.getenv("TRUSTED_HOSTS", "*").split(",") if host.strip()
        ] or ["*"]
        self.enable_docs = _bool("ENABLE_DOCS", self.environment != "production")

    def validate(self) -> None:
        if not self.authentik_enabled:
            return
        if not all((self.authentik_issuer, self.authentik_audience, self.authentik_jwks_url, self.authentik_admin_group)):
            raise RuntimeError(
                "AUTHENTIK_ISSUER, AUTHENTIK_AUDIENCE, AUTHENTIK_JWKS_URL and "
                "AUTHENTIK_ADMIN_GROUP are required when AUTHENTIK_ENABLED=true"
            )
        if len(self.authentik_issuer) > 2048:
            raise RuntimeError("AUTHENTIK_ISSUER must be at most 2048 characters")

    def ensure_directories(self) -> None:
        for path in (
            self.base_dir,
            self.sessions_dir,
            self.exports_dir,
            self.downloads_dir,
            self.logs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)
        for path in (self.base_dir, self.sessions_dir, self.exports_dir, self.logs_dir):
            try:
                path.chmod(0o700)
            except OSError:
                pass

    @staticmethod
    def apply_umask() -> None:
        os.umask(0o077)


settings = Settings()
