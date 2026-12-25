"""Tests for the updates."""

import time
from datetime import timedelta

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .server import PROFILE_ID, FakeServer


async def test_interval_is_2_minutes_while_active_and_15_otherwise(
    hass: HomeAssistant, loaded: MockConfigEntry, server: FakeServer
) -> None:
    """The integration asks more often during a session."""
    coordinator = loaded.runtime_data
    assert coordinator.update_interval == timedelta(minutes=2)
    server.sessions["result"].pop(0)
    await coordinator.async_refresh()
    assert coordinator.update_interval == timedelta(minutes=15)
    assert coordinator.data[PROFILE_ID].active is None


async def test_last_session_is_newest_completed(
    loaded: MockConfigEntry, server: FakeServer
) -> None:
    """Active and invalid sessions are not the last session."""
    coordinator = loaded.runtime_data
    assert coordinator.data[PROFILE_ID].last.id == "s-done"
    server.sessions["result"][1] |= {"sessionStatus": "COMPLETED_MANUALLY"}
    await coordinator.async_refresh()
    assert coordinator.data[PROFILE_ID].last.id == "s-invalid"


async def test_new_refresh_token_is_saved_in_entry(
    hass: HomeAssistant, loaded: MockConfigEntry, server: FakeServer
) -> None:
    """A restart after a renewal still works."""
    server.overrides["/sessions"] = {"status": 401}
    await loaded.runtime_data.async_refresh()
    assert loaded.data["refresh_token"] == "refresh-renewed-1"
    assert loaded.data["expires_at"] > time.time()


@pytest.mark.parametrize(
    ("answer", "reauth"),
    [
        ({"status": 400, "json": {"error": "invalid_grant"}}, True),
        ({"status": 503}, False),
        ({"exc": TimeoutError()}, False),
    ],
)
async def test_only_an_expired_login_starts_reauth(
    hass: HomeAssistant,
    loaded: MockConfigEntry,
    server: FakeServer,
    answer: dict,
    reauth: bool,
) -> None:
    """A server problem does not ask the user to sign in."""
    server.overrides = {"/sessions": {"status": 401}, "/connect/token": answer}
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert not loaded.runtime_data.last_update_success
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ([SOURCE_REAUTH] * reauth)


async def test_server_down_at_start_retries(
    recorder_mock: None,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    server: FakeServer,
) -> None:
    """Home Assistant tries again later."""
    server.overrides["/users/user-1"] = {"status": 503}
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """The entry can be unloaded."""
    assert await hass.config_entries.async_unload(loaded.entry_id)
    assert loaded.state is ConfigEntryState.NOT_LOADED
