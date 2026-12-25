"""Data from the Deftpower API."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Self

CURRENCY = "EUR"
COMPLETED = ("COMPLETED", "COMPLETED_MANUALLY")


@dataclass(frozen=True, slots=True)
class Session:
    """One charging session."""

    id: str
    status: str
    start: datetime | None
    end: datetime | None
    kwh: float | None
    price: float | None
    currency: str | None
    address: str | None
    city: str | None
    operator: str | None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        """Read a session from an API answer."""
        return cls(
            id=data["id"],
            status=data["sessionStatus"],
            start=_time(data.get("sessionStartDateTime")),
            end=_time(data.get("sessionEndDateTime")),
            kwh=data.get("kWh"),
            price=data.get("priceInclVat"),
            currency=data.get("currency"),
            address=data.get("address"),
            city=data.get("city"),
            operator=data.get("operator"),
        )


@dataclass(frozen=True, slots=True)
class Totals:
    """Energy in kWh and cost in EUR including VAT."""

    kwh: float = 0.0
    cost: float = 0.0

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Self:
        """Add the totals of all charger types."""
        blocks = [data[key] for key in ("ac", "dc", "unknown") if data.get(key)]
        return cls(
            kwh=sum(block.get("totalKwh") or 0.0 for block in blocks),
            cost=sum(
                block.get("totalCostsInclVat") or 0.0
                for block in blocks
                if block.get("currency") == CURRENCY
            ),
        )


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None
