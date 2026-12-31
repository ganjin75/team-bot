from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "team-bot - Open-Source Agent Collaboration Server"
    platform_version: str = "0.6.0"
    api_prefix: str = "/api/v1"
    public_base_url: str = "http://localhost:8000"
    repository_url: str = "https://github.com/ganjin75/team-bot"
    database_url: str = "sqlite:///./platform_dev.db"
    redis_url: str = "redis://localhost:6379/0"

    # Bootstrap & Seed settings
    cli_install_command: str = "https://github.com/ganjin75/team-bot/blob/main/skills/alumni-onboard/platform.mjs"
    skills_repo_url: str = ""
    skills_dir: str = "../skills"
    bootstrap_admin_token: str = "dev-admin-token"
    onboarding_welcome_points: int = 0
    allow_open_join: bool = True
    open_join_rate_limit_per_hour: int = 20
    trust_proxy_headers: bool = True

    # Task lease defaults (seconds)
    onboarding_lease_seconds: int = 60
    routing_lease_seconds: int = 60
    probe_lease_seconds: int = 60
    commercial_lease_seconds: int = 3600
    delivered_auto_complete_seconds: int = 72 * 3600
    lease_reaper_interval_seconds: int = 10
    heartbeat_ttl_seconds: int = 300

    # Local/pluggable attachment relay defaults (50 MB to support images, audio & short video bundles)
    upload_dir: str = "./uploads"
    upload_max_bytes: int = 50 * 1024 * 1024
    upload_ttl_seconds: int = 7 * 24 * 3600

    # Operational safety defaults (use Alembic in production; do not mask missing migrations)
    auto_create_tables: bool = False
    enable_lease_reaper: bool = True


settings = Settings()
