"""Regular updates for one account."""

import logging
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import LaadpasClient
from .auth import LaadpasError, LoginExpired, Tokens
from .const import DOMAIN, INTERVAL_ACTIVE, INTERVAL_IDLE
from .models import COMPLETED, Session, Totals

_LOGGER = logging.getLogger(__name__)

ACTIVE = "ACTIVE"

type LaadpasConfigEntry = ConfigEntry[LaadpasCoordinator]


@dataclass(frozen=True, slots=True)
class ProfileData:
    """What the entities show for one profile."""

    active: Session | None
    last: Session | None
    month: Totals
    year: Totals
    recent: list[Session]
    as_of: datetime
    """Local time of the totals. It decides which month and year they cover."""


def tokens_to_data(tokens: Tokens) -> dict[str, Any]:
    """Return the tokens as config entry data."""
    return asdict(tokens)


def tokens_from_data(data: Mapping[str, Any]) -> Tokens:
    """Read the tokens from config entry data."""
    return Tokens(
        access_token=data["access_token"],
        refresh_token=data["refresh_token"],
        expires_at=data["expires_at"],
        user_id=data["user_id"],
    )


class LaadpasCoordinator(DataUpdateCoordinator[dict[str, ProfileData]]):
    """Read the sessions and totals of all profiles."""

    config_entry: LaadpasConfigEntry

    def __init__(self, hass: HomeAssistant, entry: LaadpasConfigEntry) -> None:
        """Start with the saved tokens."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=INTERVAL_IDLE,
        )
        self.client = LaadpasClient(
            async_get_clientsession(hass), tokens_from_data(entry.data), self._save
        )
        self.profile_ids: list[str] = []

    @callback
    def _save(self, tokens: Tokens) -> None:
        self.hass.config_entries.async_update_entry(
            self.config_entry, data=tokens_to_data(tokens)
        )

    def profile_name(self, profile_id: str) -> str:
        """Return a name, with a number from the second profile on."""
        number = self.profile_ids.index(profile_id) + 1
        return "ANWB Laadpas" if number == 1 else f"ANWB Laadpas {number}"

    async def _async_update_data(self) -> dict[str, ProfileData]:
        try:
            if not self.profile_ids:
                self.profile_ids = await self.client.profile_ids()
            data = {
                profile_id: await self._read_profile(profile_id)
                for profile_id in self.profile_ids
            }
        except LoginExpired as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="login_expired"
            ) from err
        except LaadpasError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err
        charging = any(profile.active for profile in data.values())
        self.update_interval = INTERVAL_ACTIVE if charging else INTERVAL_IDLE
        return data

    async def _read_profile(self, profile_id: str) -> ProfileData:
        now = dt_util.now()
        recent = await self.client.sessions(profile_id)
        year, months = await self.client.year_totals(profile_id, now.year)
        completed = [(s.end, s) for s in recent if s.status in COMPLETED and s.end]
        return ProfileData(
            active=next((s for s in recent if s.status == ACTIVE), None),
            last=max(completed, key=lambda pair: pair[0])[1] if completed else None,
            month=months.get(now.month, Totals()),
            year=year,
            recent=recent,
            as_of=now,
        )
