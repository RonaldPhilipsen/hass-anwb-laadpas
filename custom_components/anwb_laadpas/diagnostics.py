"""Diagnostics without personal details."""

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .coordinator import LaadpasConfigEntry
from .models import Session


def _session(session: Session | None) -> dict[str, Any] | None:
    """Return only the fields that cannot identify a person or a place."""
    if not session:
        return None
    return {
        "status": session.status,
        "start": session.start and session.start.isoformat(),
        "end": session.end and session.end.isoformat(),
        "kwh": session.kwh,
        "price": session.price,
        "currency": session.currency,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: LaadpasConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of one account."""
    result = {
        "state": entry.state.value,
        "token_expires_at": entry.data["expires_at"],
    }
    if entry.state is not ConfigEntryState.LOADED:
        return result
    coordinator = entry.runtime_data
    return result | {
        "last_update_success": coordinator.last_update_success,
        "profiles": [
            {
                "active": _session(data.active),
                "last": _session(data.last),
                "month": {"kwh": data.month.kwh, "cost": data.month.cost},
                "year": {"kwh": data.year.kwh, "cost": data.year.cost},
                "recent": [_session(session) for session in data.recent],
            }
            for data in coordinator.data.values()
        ],
    }
