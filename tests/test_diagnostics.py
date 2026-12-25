"""Tests for the diagnostics download."""

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.anwb_laadpas.diagnostics import (
    async_get_config_entry_diagnostics,
)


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
