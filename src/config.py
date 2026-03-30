from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    anthropic_api_key: str
    twilio_account_sid: str
    twilio_auth_token: str
    slack_signing_secret: str
    slack_bot_token: str
    app_base_url: str = "http://localhost:8000"
    redis_url: str = "redis://localhost:6379/0"
    environment: str = "development"   # "development" | "staging" | "production"
    log_level: str = "INFO"

    model_config = SettingsConfigDict(env_file=".env")


@lru_cache
def get_settings() -> Settings:
    return Settings()
