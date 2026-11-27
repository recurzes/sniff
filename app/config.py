from functools import lru_cache

from pydantic import AnyHttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    api_key_n8n: SecretStr | None = None
    api_key_make: SecretStr | None = None
    api_key_zapier: SecretStr | None = None
    supabase_url: AnyHttpUrl | None = None
    supabase_secret_key: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
