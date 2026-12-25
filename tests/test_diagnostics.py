"""Tests for the diagnostics download."""

import json

from homeassistant.components.recorder import Recorder
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.anwb_laadpas.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .server import FakeServer


async def test_diagnostics_has_no_token_id_name_or_address(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """The file is safe to share, and still useful."""
    result = await async_get_config_entry_diagnostics(hass, loaded)
    text = json.dumps(result)
    for secret in (
        "access-1",
        "refresh-1",
        "user-1",
        "profile-1",
        "driver@example.com",
        "s-active",
        "Teststraat",
        "Utrecht",
        "Test Operator",
    ):
        assert secret not in text
    assert result["profiles"][0]["active"]["kwh"] == 4.5
    assert result["profiles"][0]["recent"][1]["status"] == "INVALID"
    assert result["state"] == "loaded"


async def test_diagnostics_after_a_failed_setup(
    recorder_mock: Recorder,
    hass: HomeAssistant,
    entry: MockConfigEntry,
    server: FakeServer,
) -> None:
    """The download also works when it is needed most."""
    server.overrides["/users/user-1"] = {"status": 503}
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result == {
        "state": "setup_retry",
        "token_expires_at": entry.data["expires_at"],
    }
