import logging
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from httpx2 import AsyncClient, HTTPError

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


class Supabase:
    def __init__(self, client: AsyncClient, settings: Settings):
        self.client = client
        self.settings = settings

    async def request(self, method: str, path: str, *, params=None, json=None, prefer=None):
        if self.settings.supabase_url is None or self.settings.supabase_secret_key is None:
            raise HTTPException(status_code=503, detail="Supabase is unavailable.")

        base_url = str(self.settings.supabase_url).rstrip("/")
        headers = {"apikey": self.settings.supabase_secret_key.get_secret_value()}
        if prefer:
            headers["Prefer"] = prefer
        try:
            response = await self.client.request(
                method, f"{base_url}/rest/v1/{path}", params=params, json=json, headers=headers
            )
            response.raise_for_status()
            return response.json()
        except (HTTPError, ValueError):
            logger.warning("Supabase request failed for %s %s", method, path)
            raise HTTPException(status_code=503, detail="Supabase is unavailable.") from None


def get_supabase(request: Request, settings: Annotated[Settings, Depends(get_settings)]) -> Supabase:
    return Supabase(request.app.state.supabase_http, settings)
