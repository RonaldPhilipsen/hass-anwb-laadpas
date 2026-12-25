"""Tests for the manifest."""

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from custom_components.anwb_laadpas.const import DOMAIN


async def test_manifest(hass: HomeAssistant) -> None:
    """Home Assistant accepts the manifest and installs nothing extra."""
    integration = await async_get_integration(hass, DOMAIN)
    assert integration.domain == DOMAIN
    assert integration.requirements == []
    assert integration.config_flow is True
