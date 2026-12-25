"""Tests for the entities."""

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .server import FakeServer

PREFIX = "sensor.anwb_laadpas_"
CHARGING = "binary_sensor.anwb_laadpas_charging"


@pytest.fixture(autouse=True)
def december(freezer: FrozenDateTimeFactory) -> None:
    """Use the month of the test data."""
    freezer.move_to("2026-12-20T10:00:00+00:00")


def get(hass: HomeAssistant, entity_id: str) -> State:
    """Return an entity that must exist."""
    state = hass.states.get(entity_id)
    assert state, entity_id
    return state


def value(hass: HomeAssistant, key: str) -> str:
    """Return the state of a sensor."""
    return get(hass, PREFIX + key).state


async def test_active_session_values(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """The current session is visible."""
    assert get(hass, CHARGING).state == "on"
    assert value(hass, "current_session_energy") == "4.5"
    assert value(hass, "current_session_cost") == "1.85"
    assert value(hass, "current_session_start") == "2026-12-20T09:30:00+00:00"


async def test_locations_are_off_by_default(
    hass: HomeAssistant, loaded: MockConfigEntry
) -> None:
    """An address shows where the driver was, so the user must choose it."""
    registry = er.async_get(hass)
    for key in ("current_session_location", "last_session_location"):
        assert hass.states.get(PREFIX + key) is None
        registered = registry.async_get(PREFIX + key)
        assert registered
        assert registered.disabled_by is er.RegistryEntryDisabler.INTEGRATION


@pytest.mark.usefixtures("all_entities_on")
async def test_locations_after_the_user_turns_them_on(
    hass: HomeAssistant, loaded: MockConfigEntry, server: FakeServer
) -> None:
    """The sensors show the address and the operator of the charger."""
    location = get(hass, PREFIX + "current_session_location")
    assert location.state == "Teststraat 1, Utrecht"
    assert location.attributes["operator"] == "Test Operator"
    assert value(hass, "last_session_location") == "Voorbeeldlaan 2, Delft"
    server.sessions["result"].pop(0)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert value(hass, "current_session_location") == "unknown"


async def test_active_session_without_kwh_and_price_is_unknown(
    hass: HomeAssistant, loaded: MockConfigEntry, server: FakeServer
) -> None:
    """A missing value is not zero."""
    server.sessions["result"][0] |= {"kWh": None, "priceInclVat": None}
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert get(hass, CHARGING).state == "on"
    assert value(hass, "current_session_energy") == "unknown"
    assert value(hass, "current_session_cost") == "unknown"


async def test_cost_in_other_currency_is_unknown(
    hass: HomeAssistant, loaded: MockConfigEntry, server: FakeServer
) -> None:
    """A foreign amount is not shown as euros."""
    server.sessions["result"][0] |= {"currency": "NOK"}
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert value(hass, "current_session_cost") == "unknown"


async def test_no_active_session_is_unknown_and_charging_off(
    hass: HomeAssistant, loaded: MockConfigEntry, server: FakeServer
) -> None:
    """After a session, the last session stays visible."""
    server.sessions["result"].pop(0)
    await loaded.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert get(hass, CHARGING).state == "off"
    for key in ("energy", "cost", "start"):
        assert value(hass, f"current_session_{key}") == "unknown"
    assert value(hass, "last_session_energy") == "20.25"
    assert value(hass, "last_session_cost") == "8.1"
    assert value(hass, "last_session_end") == "2026-12-18T20:15:00+00:00"


async def test_totals(hass: HomeAssistant, loaded: MockConfigEntry) -> None:
    """The totals start again each month and year."""
    assert value(hass, "energy_this_month") == "40.0"
    assert value(hass, "cost_this_month") == "16.0"
    assert value(hass, "energy_this_year") == "240.0"
    assert value(hass, "cost_this_year") == "105.0"
    month = get(hass, PREFIX + "energy_this_month").attributes
    assert month["state_class"] == "total"
    assert month["last_reset"] == "2026-12-01T00:00:00-08:00"
    year = get(hass, PREFIX + "cost_this_year").attributes
    assert year["last_reset"] == "2026-01-01T00:00:00-08:00"
