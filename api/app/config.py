from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(ROOT / ".env", ".env"), extra="ignore")

    app_name: str = "Campus Intelligence API"
    version: str = "0.1.0"
    environment: str = "development"
    database_url: str = "postgresql://campus:campus_dev_pw@localhost:5432/campus_intelligence"
    cors_origins: str = "http://localhost:3000"

    # AI gateway (PRD 13). The mock provider works offline and costs nothing.
    ai_provider: str = "mock"
    ai_api_key: str = ""
    ai_base_url: str = ""
    ai_model: str = "mock-campus-1"
    ai_timeout_seconds: float = 20.0
    ai_retries: int = 1
    ai_max_document_chars: int = 20000
    ai_daily_limit_paise: int = 5000
    ai_input_price_micros_per_1k: int = 0
    ai_output_price_micros_per_1k: int = 0

    # Admissions Desk (PRD 3).
    offer_reply_days: int = 7
    offer_expiry_interval_seconds: int = 300
    worker_enabled: bool = True
    document_storage_dir: str = "api/storage"
    document_max_bytes: int = 5 * 1024 * 1024

    # Campus Finance (PRD 6.4, 12.4).
    match_formula: str = "match-1.2"
    auto_match_from: int = 90
    auto_match_margin: int = 15
    match_date_window_days: int = 7
    statement_max_bytes: int = 2 * 1024 * 1024

    # Registrar overview, reports and outbox worker (PRD 7, 9.1, 10, 14).
    outbox_interval_seconds: int = 30
    outbox_max_attempts: int = 5
    stuck_after_days: int = 2


settings = Settings()


def allowed_origins() -> list[str]:
    return [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
