from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ONCALL_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///oncall.db"
    webhook_token: str = "change-me-webhook"
    admin_token: str = "change-me-admin"
    knowledge_dir: str = "knowledge"
    report_dir: str = "reports"
    chat_webhook_url: str = ""
    llm: str = "stub"
    embedded_worker: bool = True
    # triage limits
    max_tool_calls: int = 24
    time_budget_s: float = 10.0
    dedup_window_s: int = 600
    # tool query limits
    max_window_minutes: int = 60
    max_log_lines: int = 40
    max_metric_points: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
