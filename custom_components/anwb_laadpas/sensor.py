"""Sensors for sessions, energy and costs."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import LaadpasConfigEntry, ProfileData
from .entity import LaadpasEntity
from .models import CURRENCY, Session

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LaadpasSensorDescription(SensorEntityDescription):
    """How a sensor gets its value."""

    value: Callable[[ProfileData], float | str | datetime | None]
    period_start: Callable[[ProfileData], datetime] | None = None
    attributes: Callable[[ProfileData], dict[str, Any]] | None = None


def _cost(session: Session | None) -> float | None:
    return session.price if session and session.currency == CURRENCY else None


def _location(session: Session | None) -> str | None:
    if not session:
        return None
    return ", ".join(filter(None, (session.address, session.city))) or None


def _operator(session: Session | None) -> dict[str, Any]:
    return {"operator": session.operator} if session else {}


def _month_start(data: ProfileData) -> datetime:
    return data.as_of.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _year_start(data: ProfileData) -> datetime:
    return _month_start(data).replace(month=1)


def _energy(key: str, value: Callable[[ProfileData], float | None], **kwargs: Any):
    return LaadpasSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=2,
        value=value,
        **kwargs,
    )


def _money(key: str, value: Callable[[ProfileData], float | None], **kwargs: Any):
    return LaadpasSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement=CURRENCY,
        suggested_display_precision=2,
        value=value,
        **kwargs,
    )


def _time(key: str, value: Callable[[ProfileData], datetime | None]):
    return LaadpasSensorDescription(
        key=key,
        translation_key=key,
        device_class=SensorDeviceClass.TIMESTAMP,
        value=value,
    )


def _place(key: str, session: Callable[[ProfileData], Session | None]):
    return LaadpasSensorDescription(
        key=key,
        translation_key=key,
        # Every user of Home Assistant can read where the driver was.
        entity_registry_enabled_default=False,
        value=lambda data: _location(session(data)),
        attributes=lambda data: _operator(session(data)),
    )


MONTH = {"state_class": SensorStateClass.TOTAL, "period_start": _month_start}
YEAR = {"state_class": SensorStateClass.TOTAL, "period_start": _year_start}

SENSORS = (
    _energy("current_energy", lambda data: data.active.kwh if data.active else None),
    _money("current_cost", lambda data: _cost(data.active)),
    _time("current_start", lambda data: data.active.start if data.active else None),
    _place("current_location", lambda data: data.active),
    _energy("last_energy", lambda data: data.last.kwh if data.last else None),
    _money("last_cost", lambda data: _cost(data.last)),
    _time("last_end", lambda data: data.last.end if data.last else None),
    _place("last_location", lambda data: data.last),
    _energy("month_energy", lambda data: data.month.kwh, **MONTH),
    _money("month_cost", lambda data: data.month.cost, **MONTH),
    _energy("year_energy", lambda data: data.year.kwh, **YEAR),
    _money("year_cost", lambda data: data.year.cost, **YEAR),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LaadpasConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add all sensors for each profile."""
    coordinator = entry.runtime_data
    async_add_entities(
        LaadpasSensor(coordinator, profile_id, description)
        for profile_id in coordinator.data
        for description in SENSORS
    )


class LaadpasSensor(LaadpasEntity, SensorEntity):
    """One value."""

    entity_description: LaadpasSensorDescription

    @property
    def native_value(self) -> float | str | datetime | None:
        """Return the value."""
        return self.entity_description.value(self.profile)

    @property
    def last_reset(self) -> datetime | None:
        """Return the start of the month or year."""
        start = self.entity_description.period_start
        return start(self.profile) if start else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the operator of the charger."""
        attributes = self.entity_description.attributes
        return attributes(self.profile) if attributes else None
