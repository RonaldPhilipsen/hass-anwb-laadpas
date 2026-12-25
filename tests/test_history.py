"""Tests for the long-term statistics."""

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.anwb_laadpas.history import HourPoint, hourly_points
from custom_components.anwb_laadpas.models import Session

from .server import FakeServer

ENERGY = "anwb_laadpas:profile_1_energy"
COST = "anwb_laadpas:profile_1_cost"


def session(end: str | None, kwh: float | None = 10.0, **changes: Any) -> Session:
    """Return a completed session."""
    data = {
        "id": f"s-{end}",
        "sessionStatus": "COMPLETED",
        "sessionEndDateTime": end,
        "kWh": kwh,
        "priceInclVat": 4.0,
        "currency": "EUR",
    }
    return Session.from_api(data | changes)


def at(text: str) -> datetime:
    """Return a UTC time."""
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def test_two_sessions_in_one_hour_are_added() -> None:
    """One hour has one point."""
    points = hourly_points(
        [session("2026-12-01T10:05:00Z"), session("2026-12-01T10:55:00Z", 5.5)]
    )
    assert points == [HourPoint(at("2026-12-01T10:00"), 15.5, 15.5, 8.0, 8.0)]


def test_sums_increase_in_time_order() -> None:
    """The order of the input does not matter."""
    points = hourly_points(
        [session("2026-12-03T10:00:00Z", 1.0), session("2026-12-01T10:00:00Z", 2.0)]
    )
    assert [(p.start.day, p.kwh, p.kwh_sum, p.cost_sum) for p in points] == [
        (1, 2.0, 2.0, 4.0),
        (3, 1.0, 3.0, 8.0),
    ]


def test_invalid_active_and_endless_sessions_are_skipped() -> None:
    """Only completed sessions count."""
    end = "2026-12-01T10:00:00Z"
    assert not hourly_points(
        [
            session(end, sessionStatus="INVALID"),
            session(end, sessionStatus="ACTIVE"),
            session(None),
        ]
    )


def test_other_currency_and_missing_values() -> None:
    """A foreign price adds energy only, and a missing value adds nothing."""
    points = hourly_points(
        [
            session("2026-12-01T10:00:00Z", currency="NOK"),
            session("2026-12-01T10:01:00Z", None, priceInclVat=None),
        ]
    )
    assert [(p.kwh, p.cost) for p in points] == [(10.0, 0.0)]


def test_session_across_clock_change_counts_once_in_utc_end_hour() -> None:
    """02:30 happens twice in the Netherlands on this day."""
    points = hourly_points(
        [session("2026-10-25T02:30:00+02:00"), session("2026-10-25T02:30:00+01:00")]
    )
    assert [p.start for p in points] == [at("2026-10-25T00:00"), at("2026-10-25T01:00")]


@pytest.fixture(autouse=True)
def december(freezer: FrozenDateTimeFactory) -> None:
    """Use the month of the test data."""
    freezer.move_to("2026-12-20T10:00:00+00:00")


async def settle(hass: HomeAssistant) -> None:
    """Wait for the history task and the recorder."""
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)


async def poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Run one regular update."""
    await entry.runtime_data.async_refresh()
    await settle(hass)


async def read(hass: HomeAssistant, statistic_id: str) -> list[tuple[float, float]]:
    """Return the hourly change and running total from the database."""
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2020, 1, 1, tzinfo=UTC),
        None,
        {statistic_id},
        "hour",
        None,
        {"state", "sum"},
    )
    return [
        (row["state"] or 0.0, row["sum"] or 0.0) for row in result.get(statistic_id, [])
    ]


def completed(number: int, **changes: Any) -> dict[str, Any]:
    """Return a completed session as the API sends it, newest first."""
    end = datetime(2026, 12, 19, 12, tzinfo=UTC) - timedelta(days=number)
    return {
        "id": f"s{number}",
        "sessionStatus": "COMPLETED",
        "sessionEndDateTime": end.isoformat(),
        "kWh": 10.0,
        "priceInclVat": 4.0,
        "currency": "EUR",
    } | changes


@pytest.fixture
def pages(server: FakeServer) -> list[dict[str, Any]]:
    """Give the server three pages of history before the setup."""
    server.pages = [completed(n) for n in range(45)]
    return server.pages


async def test_history_covers_all_pages(
    pages: list[dict[str, Any]], loaded: MockConfigEntry, hass: HomeAssistant
) -> None:
    """The graphs start before the installation."""
    await settle(hass)
    energy = await read(hass, ENERGY)
    assert len(energy) == 45
    assert energy[-1] == (10.0, 450.0)
    assert (await read(hass, COST))[-1] == (4.0, 180.0)


async def test_corrected_price_changes_later_sums(
    pages: list[dict[str, Any]], loaded: MockConfigEntry, hass: HomeAssistant
) -> None:
    """A correction in the newest page arrives with a regular update."""
    await settle(hass)
    pages[1]["priceInclVat"] = 5.0
    await poll(hass, loaded)
    assert (await read(hass, COST))[-2:] == [(5.0, 177.0), (4.0, 181.0)]


async def test_session_that_becomes_invalid_disappears(
    pages: list[dict[str, Any]], loaded: MockConfigEntry, hass: HomeAssistant
) -> None:
    """An old hour does not stay in the graph."""
    await settle(hass)
    pages[1]["sessionStatus"] = "INVALID"
    await poll(hass, loaded)
    energy = await read(hass, ENERGY)
    assert len(energy) == 44
    assert energy[-1] == (10.0, 440.0)


async def test_old_correction_arrives_after_a_day(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The complete history is read once a day."""
    await settle(hass)
    pages[44]["kWh"] = 11.0
    await poll(hass, loaded)
    assert (await read(hass, ENERGY))[-1] == (10.0, 450.0)
    freezer.tick(timedelta(hours=24, minutes=1))
    async_fire_time_changed(hass)
    await settle(hass)
    assert (await read(hass, ENERGY))[-1] == (10.0, 451.0)


async def test_failed_history_read_is_repeated_and_keeps_statistics(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    server: FakeServer,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A problem halfway changes nothing, and the next update tries again."""
    await settle(hass)
    pages[44]["kWh"] = 11.0
    freezer.tick(timedelta(hours=25))
    server.fail_offset = 40
    await poll(hass, loaded)
    assert (await read(hass, ENERGY))[-1] == (10.0, 450.0)
    server.fail_offset = None
    await poll(hass, loaded)
    assert (await read(hass, ENERGY))[-1] == (10.0, 451.0)


async def test_sessions_that_the_server_removes_stay(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The local copy keeps old sessions, also after a restart."""
    await settle(hass)
    del pages[10:]
    freezer.tick(timedelta(hours=25))
    await hass.config_entries.async_reload(loaded.entry_id)
    await poll(hass, loaded)
    assert len(await read(hass, ENERGY)) == 45


async def test_unchanged_sessions_do_not_publish(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A normal update does not write to the database."""
    await settle(hass)
    calls: list[str] = []
    monkeypatch.setattr(
        "custom_components.anwb_laadpas.history.async_add_external_statistics",
        lambda hass, metadata, points: calls.append(metadata["statistic_id"]),
    )
    await poll(hass, loaded)
    assert calls == []
    pages[0]["kWh"] = 12.0
    await poll(hass, loaded)
    assert calls == [ENERGY, COST]


async def test_running_session_does_not_touch_the_database(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """New values of an active session cause no writes."""
    await settle(hass)
    writes: list[str] = []
    monkeypatch.setattr(
        "custom_components.anwb_laadpas.history.async_add_external_statistics",
        lambda hass, metadata, points: writes.append(metadata["statistic_id"]),
    )
    active = completed(-1, sessionStatus="ACTIVE", sessionEndDateTime=None)
    pages.insert(0, active)
    for kwh in (1.0, 2.0, 3.0):
        active["kWh"] = kwh
        await poll(hass, loaded)
    assert writes == []
    [key] = [key for key in hass_storage if key.startswith("anwb_laadpas")]
    assert "s-1" not in hass_storage[key]["data"]["profile-1"]


async def test_correction_does_not_clear_the_graphs(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rows are only cleared when an hour disappears."""
    await settle(hass)
    cleared: list[list[str]] = []
    recorder = get_instance(hass)
    original = recorder.async_clear_statistics
    monkeypatch.setattr(
        recorder,
        "async_clear_statistics",
        lambda ids: (cleared.append(ids), original(ids)),
    )
    pages[1]["kWh"] = 11.0
    await poll(hass, loaded)
    assert cleared == []
    pages[1]["sessionStatus"] = "INVALID"
    await poll(hass, loaded)
    assert cleared == [[ENERGY, COST]]


async def test_failing_full_read_does_not_block_the_graphs(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    server: FakeServer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The local copy and the newest page are enough, with one warning."""
    await settle(hass)
    get_instance(hass).async_clear_statistics([ENERGY, COST])
    server.fail_offset = 20
    pages[0]["kWh"] = 12.0
    await hass.config_entries.async_reload(loaded.entry_id)
    await poll(hass, loaded)
    await poll(hass, loaded)
    assert (await read(hass, ENERGY))[-1] == (12.0, 452.0)
    assert caplog.text.count("Cannot read the complete history") == 1


async def test_failed_save_is_repaired_by_the_next_update(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
) -> None:
    """A full disk does not hide a change for good."""
    await settle(hass)
    pages[0]["kWh"] = 12.0
    with patch(
        "custom_components.anwb_laadpas.history.Store.async_save", side_effect=OSError
    ):
        await poll(hass, loaded)
    await poll(hass, loaded)
    assert (await read(hass, ENERGY))[-1] == (12.0, 452.0)


async def test_session_with_a_new_id_counts_once(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The full read removes the replaced session."""
    await settle(hass)
    pages[3]["id"] = "replacement"
    freezer.tick(timedelta(hours=25))
    await poll(hass, loaded)
    assert (await read(hass, ENERGY))[-1] == (10.0, 450.0)


async def test_unreadable_session_removes_nothing(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
) -> None:
    """One bad item does not block or reduce the history."""
    await settle(hass)
    pages[30]["sessionEndDateTime"] = "not a time"
    pages[31]["kWh"] = 11.0
    freezer.tick(timedelta(hours=25))
    await poll(hass, loaded)
    assert (await read(hass, ENERGY))[-1] == (10.0, 451.0)


async def test_removing_the_entry_removes_the_local_copy_only(
    pages: list[dict[str, Any]],
    loaded: MockConfigEntry,
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
) -> None:
    """The graphs stay, and the copy has no address."""
    await settle(hass)
    [key] = [key for key in hass_storage if key.startswith("anwb_laadpas")]
    assert set(hass_storage[key]["data"]["profile-1"]["s0"]) == {
        "end",
        "kwh",
        "price",
        "currency",
        "status",
    }
    await hass.config_entries.async_remove(loaded.entry_id)
    await settle(hass)
    assert key not in hass_storage
    assert len(await read(hass, ENERGY)) == 45
