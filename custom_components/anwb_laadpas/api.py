"""Requests to the Deftpower API."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aiohttp import ClientError, ClientSession
from yarl import URL

from .auth import (
    TIMEOUT,
    LaadpasConnectionError,
    LaadpasError,
    LoginExpired,
    Tokens,
    raise_if_unavailable,
    refresh,
)
from .const import API_URL, APP_HEADERS
from .models import Session, Totals

_LOGGER = logging.getLogger(__name__)

PAGE_SIZE = 20
RENEW_BEFORE = 60


@dataclass(frozen=True, slots=True)
class History:
    """All sessions of a profile."""

    sessions: list[Session]
    complete: bool
    """False if an item was not readable."""


class LaadpasClient:
    """Read data for one account."""

    def __init__(
        self,
        session: ClientSession,
        tokens: Tokens,
        on_tokens: Callable[[Tokens], None],
    ) -> None:
        """Call on_tokens after each renewal, so that the caller can save them."""
        self.tokens = tokens
        self._session = session
        self._on_tokens = on_tokens
        self._lock = asyncio.Lock()

    async def profile_ids(self) -> list[str]:
        """Return the profiles of the user."""
        answer = await self._get(f"v1/users/{self.tokens.user_id}")
        try:
            return list(answer["profileIds"])
        except (KeyError, TypeError) as err:
            raise LaadpasError("unexpected user answer") from err

    async def sessions(self, profile_id: str) -> list[Session]:
        """Return the newest page of sessions."""
        return (await self._page(profile_id, 0))[1]

    async def all_sessions(self, profile_id: str) -> History:
        """Return the complete history."""
        found: dict[str, Session] = {}
        offset = 0
        complete = True
        while True:
            size, page = await self._page(profile_id, offset)
            complete = complete and len(page) == size
            known = len(found)
            found |= {session.id: session for session in page}
            offset += size
            if size < PAGE_SIZE or len(found) == known:
                return History(list(found.values()), complete)

    async def _page(self, profile_id: str, offset: int) -> tuple[int, list[Session]]:
        """Return the size of a page and its readable sessions, newest first."""
        query: dict[str, str | int] = {"limit": PAGE_SIZE, "profileId": profile_id}
        if offset:
            query["offset"] = offset
        answer = await self._get("v1/sessions", query)
        if not isinstance(answer, list):
            raise LaadpasError("unexpected session answer")
        sessions = []
        for item in answer:
            try:
                sessions.append(Session.from_api(item))
            except (KeyError, TypeError, ValueError) as err:
                _LOGGER.debug("Skipped a session: %s", type(err).__name__)
        if answer and not sessions:
            raise LaadpasError("no readable session")
        return len(answer), sessions

    async def year_totals(
        self, profile_id: str, year: int
    ) -> tuple[Totals, dict[int, Totals]]:
        """Return the totals of a year, and of each month in it."""
        answer = await self._get(
            f"v1/users/{self.tokens.user_id}/profiles/{profile_id}/session-statistics",
            {"year": year},
        )
        try:
            for item in answer["years"]:
                if item["year"] == year:
                    return Totals.from_api(item), {
                        month["month"]: Totals.from_api(month)
                        for month in item.get("months") or []
                    }
        except (KeyError, TypeError, AttributeError) as err:
            raise LaadpasError("unexpected statistics answer") from err
        return Totals(), {}

    async def _get(self, path: str, query: dict[str, str | int] | None = None) -> Any:
        """Return the content of an answer, without its result wrapper."""
        url = URL(API_URL + path).with_query(query)
        if self.tokens.expires_at - RENEW_BEFORE < time.time():
            await self._renew(self.tokens)
        used = self.tokens
        status, answer = await self._request(url, used)
        if status == 401:
            await self._renew(used)
            status, answer = await self._request(url, self.tokens)
            if status == 401:
                raise LoginExpired
        if status != 200:
            raise LaadpasError(f"HTTP {status}")
        if isinstance(answer, dict) and "result" in answer:
            return answer["result"]
        return answer

    async def _request(self, url: URL, tokens: Tokens) -> tuple[int, Any]:
        headers = APP_HEADERS | {"Authorization": f"Bearer {tokens.access_token}"}
        try:
            async with self._session.get(
                url, headers=headers, timeout=TIMEOUT
            ) as response:
                raise_if_unavailable(response.status)
                if response.status != 200:
                    return response.status, None
                return 200, await response.json(content_type=None)
        except (ClientError, TimeoutError, ValueError) as err:
            raise LaadpasConnectionError(type(err).__name__) from err

    async def _renew(self, used: Tokens) -> None:
        async with self._lock:
            if self.tokens is not used:
                return  # Another request renewed them while this one waited.
            self.tokens = await refresh(self._session, used)
            self._on_tokens(self.tokens)
