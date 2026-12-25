"""The ANWB Laadpas integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import LaadpasConfigEntry, LaadpasCoordinator
from .history import HistorySync, async_remove_history

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: LaadpasConfigEntry) -> bool:
    """Set up one account."""
    coordinator = LaadpasCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await HistorySync(hass, entry).async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LaadpasConfigEntry) -> bool:
    """Unload one account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: LaadpasConfigEntry) -> None:
    """Remove the local copy of the sessions."""
    await async_remove_history(hass, entry.entry_id)
