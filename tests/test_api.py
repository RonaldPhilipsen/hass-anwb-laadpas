"""Tests for the API client."""

import asyncio
import time
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.anwb_laadpas.api import LaadpasClient
from custom_components.anwb_laadpas.auth import (
    LaadpasConnectionError,
    LaadpasError,
    LoginExpired,
    Tokens,
)
from custom_components.anwb_laadpas.models import Session, Totals

from .server import PROFILE_ID, USER_ID, FakeServer


@pytest.fixture
def saved() -> list[Tokens]:
    """Collect the tokens that the client wants to save."""
    return []


@pytest.fixture
def client(
    hass: HomeAssistant, server: FakeServer, saved: list[Tokens]
) -> LaadpasClient:
    """Return a client with valid tokens."""
    tokens = Tokens("access-1", "refresh-1", time.time() + 3600, USER_ID)
    return LaadpasClient(async_get_clientsession(hass), tokens, saved.append)


def item(number: int) -> dict:
    """Return one session as the API sends it."""
    return {"id": f"s{number}", "sessionStatus": "COMPLETED"}


async def test_profile_ids(client: LaadpasClient) -> None:
    """The user answer lists the profiles."""
    assert await client.profile_ids() == [PROFILE_ID]


async def test_sessions(client: LaadpasClient, server: FakeServer) -> None:
    """Sessions are parsed, and an open session has no end."""
    active, _, done = await client.sessions(PROFILE_ID)
    assert (active.status, active.end, active.kwh) == ("ACTIVE", None, 4.5)
    assert done == Session(
        id="s-done",
        status="COMPLETED",
        start=datetime(2026, 12, 18, 17, 5, tzinfo=UTC),
        end=datetime(2026, 12, 18, 20, 15, tzinfo=UTC),
        kwh=20.25,
        price=8.1,
        currency="EUR",
        address="Voorbeeldlaan 2",
        city="Delft",
        operator="Other Operator",
    )
    assert server.requests[-1][1].query == {"limit": "20", "profileId": PROFILE_ID}


def test_session_null_values_stay_none() -> None:
    """A missing value is unknown, not zero."""
    session = Session.from_api(
        {"id": "x", "sessionStatus": "ACTIVE", "kWh": None, "priceInclVat": None}
    )
    assert session.kwh is None
    assert session.price is None
    assert session.start is None


async def test_all_sessions_reads_until_short_page(
    client: LaadpasClient, server: FakeServer
) -> None:
    """The history continues after the first page."""
    server.pages = [item(n) for n in range(25)]
    history = await client.all_sessions(PROFILE_ID)
    assert [s.id for s in history.sessions] == [f"s{n}" for n in range(25)]
    assert history.complete
    assert len(server.paths("/sessions")) == 2


async def test_all_sessions_stops_when_page_repeats(
    client: LaadpasClient, server: FakeServer
) -> None:
    """A server that ignores the offset does not cause an endless loop."""
    server.overrides["/sessions"] = {"json": {"result": [item(n) for n in range(20)]}}
    assert len((await client.all_sessions(PROFILE_ID)).sessions) == 20


async def test_unreadable_session_is_skipped(
    client: LaadpasClient, server: FakeServer, caplog: pytest.LogCaptureFixture
) -> None:
    """One bad item does not end the reading, and its content is not logged."""
    server.pages = [item(n) for n in range(25)]
    server.pages[3] = {"address": "Teststraat 1"}
    history = await client.all_sessions(PROFILE_ID)
    assert len(history.sessions) == 24
    assert not history.complete
    assert "Teststraat" not in caplog.text


async def test_year_totals_add_ac_dc_and_unknown(client: LaadpasClient) -> None:
    """The totals cover all charger types."""
    year, months = await client.year_totals(PROFILE_ID, 2026)
    assert year == Totals(240.0, 105.0)
    assert months == {12: Totals(40.0, 16.0)}


async def test_year_totals_without_data_are_zero(client: LaadpasClient) -> None:
    """A new year starts at zero."""
    assert await client.year_totals(PROFILE_ID, 2027) == (Totals(0.0, 0.0), {})


async def test_year_totals_without_months(
    client: LaadpasClient, server: FakeServer
) -> None:
    """A year without a month list still has a total."""
    server.statistics["years"][0]["months"] = None
    assert await client.year_totals(PROFILE_ID, 2026) == (Totals(240.0, 105.0), {})


async def test_year_totals_count_only_euro_costs(
    client: LaadpasClient, server: FakeServer
) -> None:
    """Another currency adds energy but no cost, and empty blocks are fine."""
    year = server.statistics["years"][0]
    year["dc"]["currency"] = "NOK"
    year["unknown"] = None
    totals, _ = await client.year_totals(PROFILE_ID, 2026)
    assert totals == Totals(230.5, 80.0)


async def test_client_refreshes_before_expiry_and_calls_on_tokens(
    client: LaadpasClient, saved: list[Tokens], server: FakeServer
) -> None:
    """The client renews early and passes the new tokens on."""
    client.tokens = replace(client.tokens, expires_at=time.time() + 30)
    await client.profile_ids()
    assert server.renewals == 1
    assert [t.refresh_token for t in saved] == ["refresh-renewed-1"]


async def test_parallel_requests_refresh_once(
    client: LaadpasClient, server: FakeServer
) -> None:
    """Parallel requests share one renewal."""
    client.tokens = replace(client.tokens, expires_at=0)
    await asyncio.gather(*(client.profile_ids() for _ in range(5)))
    assert server.renewals == 1


async def test_401_refreshes_and_retries_once(
    client: LaadpasClient, server: FakeServer
) -> None:
    """A second rejection after a renewal needs the user."""
    server.overrides["/sessions"] = {"status": 401}
    with pytest.raises(LoginExpired):
        await client.sessions(PROFILE_ID)
    assert server.renewals == 1
    assert len(server.paths("/sessions")) == 2


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"status": 503}, LaadpasConnectionError),
        ({"exc": TimeoutError()}, LaadpasConnectionError),
        ({"text": "<html>"}, LaadpasConnectionError),
        ({"status": 404}, LaadpasError),
        ({"json": {"other": 1}}, LaadpasError),
        ({"json": {"result": [{"no": "id"}]}}, LaadpasError),
    ],
)
async def test_errors(
    client: LaadpasClient,
    server: FakeServer,
    answer: dict,
    error: type[LaadpasError],
) -> None:
    """All problems become errors of this integration."""
    server.overrides["/sessions"] = answer
    with pytest.raises(LaadpasError) as caught:
        await client.sessions(PROFILE_ID)
    assert type(caught.value) is error
