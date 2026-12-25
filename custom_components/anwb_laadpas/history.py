"""Local copy of all sessions, and the long-term statistics made from it."""

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify
from homeassistant.util.unit_conversion import EnergyConverter

from .auth import LaadpasError
from .const import DOMAIN, INTERVAL_HISTORY
from .coordinator import LaadpasConfigEntry, LaadpasCoordinator
from .models import COMPLETED, CURRENCY, Session

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1


@dataclass(frozen=True, slots=True)
class HourPoint:
    """Energy and cost of the sessions that ended in one hour."""

    start: datetime
    kwh: float
    kwh_sum: float
    cost: float
    cost_sum: float


def hourly_points(sessions: Iterable[Session]) -> list[HourPoint]:
    """Add completed sessions per UTC hour, with running totals."""
    hours: defaultdict[datetime, list[Session]] = defaultdict(list)
    for session in sessions:
        if session.status in COMPLETED and session.end:
            end = session.end.astimezone(UTC)
            hours[end.replace(minute=0, second=0, microsecond=0)].append(session)
    points: list[HourPoint] = []
    kwh_sum = cost_sum = 0.0
    for start in sorted(hours):
        kwh = sum(s.kwh or 0.0 for s in hours[start])
        cost = sum(s.price or 0.0 for s in hours[start] if s.currency == CURRENCY)
        kwh_sum += kwh
        cost_sum += cost
        points.append(HourPoint(start, kwh, kwh_sum, cost, cost_sum))
    return points


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORE_VERSION, f"{DOMAIN}.{entry_id}", private=True)


async def async_remove_history(hass: HomeAssistant, entry_id: str) -> None:
    """Remove the local copy. The statistics stay."""
    await _store(hass, entry_id).async_remove()


class SessionHistory:
    """Keep all sessions of one account, also when the server drops them."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Use one file per account."""
        self._hass = hass
        self._store = _store(hass, entry_id)
        self._data: dict[str, dict[str, dict[str, Any]]] = {}
        self._published: dict[str, list[HourPoint]] = {}

    async def async_load(self) -> None:
        """Read the local copy."""
        self._data = await self._store.async_load() or {}

    async def async_merge(
        self, profile_id: str, sessions: Iterable[Session], *, complete: bool = False
    ) -> None:
        """Add or replace completed sessions.

        A complete history also removes sessions that the server replaced. Sessions
        older than the oldest one in the answer stay, because the server can drop
        old history.
        """
        known = self._data.get(profile_id, {})
        new = dict(known)
        received = {session.id: session for session in sessions}
        for key, session in received.items():
            if session.status in COMPLETED or key in known:
                new[key] = {
                    "end": session.end and session.end.isoformat(),
                    "kwh": session.kwh,
                    "price": session.price,
                    "currency": session.currency,
                    "status": session.status,
                }
        ends = [session.end for session in received.values() if session.end]
        if complete and ends:
            oldest = min(ends)
            for key in known.keys() - received.keys():
                end = known[key]["end"]
                if end and datetime.fromisoformat(end) >= oldest:
                    del new[key]
        if new == known:
            return
        data = self._data | {profile_id: new}
        await self._store.async_save(data)
        self._data = data

    @callback
    def async_publish(self, profile_id: str, name: str) -> None:
        """Write the statistics of one profile if they changed."""
        points = hourly_points(
            Session.from_api(
                {
                    "id": key,
                    "sessionStatus": item["status"],
                    "sessionEndDateTime": item["end"],
                    "kWh": item["kwh"],
                    "priceInclVat": item["price"],
                    "currency": item["currency"],
                }
            )
            for key, item in self._data.get(profile_id, {}).items()
        )
        before = self._published.get(profile_id, [])
        if points == before:
            return
        self._published[profile_id] = points
        prefix = f"{DOMAIN}:{slugify(profile_id)}"
        energy = StatisticMetaData(
            statistic_id=f"{prefix}_energy",
            source=DOMAIN,
            name=f"{name} energy",
            unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            unit_class=EnergyConverter.UNIT_CLASS,
            has_sum=True,
            mean_type=StatisticMeanType.NONE,
        )
        cost = StatisticMetaData(
            statistic_id=f"{prefix}_cost",
            source=DOMAIN,
            name=f"{name} cost",
            unit_of_measurement=CURRENCY,
            unit_class=None,
            has_sum=True,
            mean_type=StatisticMeanType.NONE,
        )
        # The import replaces existing hours. Only an hour that disappeared needs
        # a clear first. The recorder runs these jobs in order.
        if {point.start for point in before} - {point.start for point in points}:
            get_instance(self._hass).async_clear_statistics(
                [energy["statistic_id"], cost["statistic_id"]]
            )
        if not points:
            return
        async_add_external_statistics(
            self._hass,
            energy,
            [StatisticData(start=p.start, state=p.kwh, sum=p.kwh_sum) for p in points],
        )
        async_add_external_statistics(
            self._hass,
            cost,
            [
                StatisticData(start=p.start, state=p.cost, sum=p.cost_sum)
                for p in points
            ],
        )


class HistorySync:
    """Update the history after each regular update."""

    def __init__(self, hass: HomeAssistant, entry: LaadpasConfigEntry) -> None:
        """Prepare the sync for one account."""
        self._hass = hass
        self._entry = entry
        self._coordinator: LaadpasCoordinator = entry.runtime_data
        self._history = SessionHistory(hass, entry.entry_id)
        self._full_read: datetime | None = None
        self._warned = False
        self._running = False

    async def async_start(self) -> None:
        """Publish the local copy and follow the regular updates."""
        await self._history.async_load()
        for profile_id in self._coordinator.data:
            self._publish(profile_id)
        self._entry.async_on_unload(
            self._coordinator.async_add_listener(self._async_updated)
        )
        self._async_updated()

    @callback
    def _publish(self, profile_id: str) -> None:
        self._history.async_publish(
            profile_id, self._coordinator.profile_name(profile_id)
        )

    @callback
    def _async_updated(self) -> None:
        if self._running or not self._coordinator.last_update_success:
            return
        self._running = True
        self._entry.async_create_background_task(
            self._hass, self._async_sync(), f"{DOMAIN} history"
        )

    async def _async_sync(self) -> None:
        """Use the newest page each time, and read everything once a day."""
        try:
            for profile_id, data in self._coordinator.data.items():
                await self._history.async_merge(profile_id, data.recent)
                self._publish(profile_id)
            now = dt_util.utcnow()
            if self._full_read and now - self._full_read < INTERVAL_HISTORY:
                return
            for profile_id in self._coordinator.data:
                history = await self._coordinator.client.all_sessions(profile_id)
                await self._history.async_merge(
                    profile_id, history.sessions, complete=history.complete
                )
                self._publish(profile_id)
            self._full_read = now
            self._warned = False
        except LaadpasError as err:
            # The next regular update tries again and reports login problems.
            if not self._warned:
                _LOGGER.warning(
                    "Cannot read the complete history: %s: %s", type(err).__name__, err
                )
                self._warned = True
        except (OSError, HomeAssistantError) as err:
            _LOGGER.error("Cannot save the history: %s", type(err).__name__)
        finally:
            self._running = False
