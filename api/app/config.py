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


settings = Settings()


def allowed_origins() -> list[str]:
    return [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
