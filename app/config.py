from functools import lru_cache
from typing import Annotated

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    api_key_n8n: SecretStr | None = None
    api_key_make: SecretStr | None = None
    api_key_zapier: SecretStr | None = None
    supabase_url: AnyHttpUrl | None = None
    supabase_secret_key: SecretStr | None = None
    alert_webhook_url: AnyHttpUrl | None = None
    alert_webhook_secret: SecretStr | None = None
    alert_cooldown_minutes: Annotated[int, Field(ge=1, le=2_147_483_647)] = 60
    status_page_key: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
