from hmac import compare_digest
from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader
from pydantic import SecretStr

from app.config import Settings, get_settings

Platform = Literal["n8n", "make", "zapier"]


def require_api_key(
    key: Annotated[str | None, Depends(APIKeyHeader(name="X-API-Key", auto_error=False))],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Platform:
    if key:
        submitted_key = key.encode()
        platform_keys: dict[Platform, SecretStr | None] = {
            "n8n": settings.api_key_n8n,
            "make": settings.api_key_make,
            "zapier": settings.api_key_zapier,
        }
        match = None
        for platform, configured_key in platform_keys.items():
            if configured_key and compare_digest(
                submitted_key, configured_key.get_secret_value().encode()
            ):
                match = platform
        if match is not None:
            return match

    raise HTTPException(status_code=401, detail="Missing or invalid API key.")
