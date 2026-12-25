"""Shared parts of the entities."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import LaadpasCoordinator, ProfileData


class LaadpasEntity(CoordinatorEntity[LaadpasCoordinator]):
    """One value of one profile."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: LaadpasCoordinator,
        profile_id: str,
        description: EntityDescription,
    ) -> None:
        """Connect the entity to its profile."""
        super().__init__(coordinator)
        self.entity_description = description
        self._profile_id = profile_id
        self._attr_unique_id = f"{profile_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, profile_id)},
            name=coordinator.profile_name(profile_id),
            manufacturer="ANWB",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def profile(self) -> ProfileData:
        """Return the newest data of the profile."""
        return self.coordinator.data[self._profile_id]
