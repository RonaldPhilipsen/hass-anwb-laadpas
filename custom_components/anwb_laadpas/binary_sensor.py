"""Shows whether a charging session is active."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import LaadpasConfigEntry
from .entity import LaadpasEntity

PARALLEL_UPDATES = 0

CHARGING = BinarySensorEntityDescription(
    key="charging", device_class=BinarySensorDeviceClass.BATTERY_CHARGING
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LaadpasConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add one entity per profile."""
    coordinator = entry.runtime_data
    async_add_entities(
        ChargingSensor(coordinator, profile_id, CHARGING)
        for profile_id in coordinator.data
    )


class ChargingSensor(LaadpasEntity, BinarySensorEntity):
    """On during an active session."""

    @property
    def is_on(self) -> bool:
        """Return whether a session is active."""
        return self.profile.active is not None
