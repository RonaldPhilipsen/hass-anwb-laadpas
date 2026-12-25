"""Shared test fixtures."""

import logging
import time
from collections.abc import Generator
from unittest.mock import PropertyMock, patch

import pytest
from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.anwb_laadpas.const import DOMAIN

from .server import USER_ID, FakeServer

# The test plugin logs every SQL statement of the recorder.
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    recorder_db_url: str, enable_custom_integrations: None
) -> None:
    """Let Home Assistant load the integration from this repository."""


@pytest.fixture
def server(aioclient_mock: AiohttpClientMocker) -> FakeServer:
    """Return the fake server that answers all requests."""
    return FakeServer(aioclient_mock)


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    """Return an account that is already signed in."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="ANWB account",
        unique_id=USER_ID,
        data={
            "access_token": "access-1",
            "refresh_token": "refresh-1",
            "expires_at": time.time() + 604800,
            "user_id": USER_ID,
        },
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def all_entities_on() -> Generator[None]:
    """Turn on the entities that are off by default."""
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default",
        PropertyMock(return_value=True),
    ):
        yield


@pytest.fixture
async def loaded(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    server: FakeServer,
) -> MockConfigEntry:
    """Return an account that is set up against the fake server."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
