"""Small async client for the GOAL API REST endpoints the integration uses."""

from __future__ import annotations

from typing import Any

import aiohttp

from .const import API_BASE


class GoalApiError(Exception):
    """Network or server error."""


class GoalApiAuthError(GoalApiError):
    """The API key was refused."""


class GoalApiClient:
    """GET-only client; every call costs one request of the daily quota."""

    def __init__(self, session: aiohttp.ClientSession, api_key: str) -> None:
        self._session = session
        self._headers = {"Authorization": f"Bearer {api_key.strip()}"}

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            async with self._session.get(
                f"{API_BASE}{path}", headers=self._headers, params=params, timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                if resp.status in (401, 403):
                    raise GoalApiAuthError(f"HTTP {resp.status}")
                if resp.status >= 400:
                    raise GoalApiError(f"HTTP {resp.status} on {path}")
                body = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise GoalApiError(str(err)) from err
        if not isinstance(body, dict) or body.get("success") is False:
            raise GoalApiError(f"unexpected answer on {path}")
        return body.get("data")

    async def search_teams(self, query: str) -> list[dict[str, Any]]:
        data = await self._get("/teams", {"search": query, "limit": 25})
        return data if isinstance(data, list) else []

    async def team_fixtures(self, team_id: str, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        data = await self._get(f"/teams/{team_id}/fixtures", {"limit": limit, "offset": offset})
        return data if isinstance(data, list) else []

    async def team_upcoming(self, team_id: str, limit: int = 15) -> list[dict[str, Any]]:
        data = await self._get(f"/teams/{team_id}/upcoming", {"limit": limit})
        return data if isinstance(data, list) else []

    async def fixture_events(self, fixture_id: str) -> list[dict[str, Any]]:
        data = await self._get(f"/fixtures/{fixture_id}/events")
        return data if isinstance(data, list) else []
