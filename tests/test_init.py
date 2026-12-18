"""Tests for setup, polling, persistence and events."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

from bleak.exc import BleakError
import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wellue_bpw1.const import DOMAIN, EVENT_BLOOD_PRESSURE
from custom_components.wellue_bpw1.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import (
    ADDRESS,
    TITLE,
    FakeWatch,
    build_steps_frame,
    encode_date,
    setup_and_poll,
    sync_responses,
)

pytestmark = pytest.mark.usefixtures("enable_bluetooth", "eastern_time")

PREFIX = "sensor.bpw1_5566"


def state(hass: HomeAssistant, key: str) -> str:
    st = hass.states.get(f"{PREFIX}_{key}")
    assert st is not None, f"{PREFIX}_{key} missing"
    return st.state


def collect_events(hass: HomeAssistant) -> list[Event]:
    events: list[Event] = []

    @callback
    def _listener(event: Event) -> None:
        events.append(event)

    hass.bus.async_listen(EVENT_BLOOD_PRESSURE, _listener)
    return events


async def test_poll_fills_sensors(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    fake_watch: FakeWatch,
    mock_connect: Any,
) -> None:
    """An advertisement triggers a poll that sets the clock, syncs and disconnects."""
    today = dt_util.now().date()
    fake_watch.responses[(0x01, 0x00)] = sync_responses(
        [build_steps_frame(encode_date(today), [100, 250, 0] + [0] * 21)]
    )
    await setup_and_poll(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert fake_watch.commands() == [(0x00, 0x00), (0x09, 0x00), (0x02, 0x08), (0x01, 0x00)]
    assert fake_watch.disconnected

    # Latest of the 14 history readings: 2026-01-21 08:00:00, 126/82, pulse 74.
    assert state(hass, "systolic") == "126"
    assert state(hass, "diastolic") == "82"
    assert state(hass, "pulse") == "74"
    assert state(hass, "last_measurement") == "2026-01-21T13:00:00+00:00"
    assert hass.states.get(f"{PREFIX}_last_measurement").attributes["started_on_watch"] is False
    assert state(hass, "heart_rate") == "72"
    assert state(hass, "blood_oxygen") == "98"
    assert state(hass, "steps_today") == "350"
    assert state(hass, "battery") == "87"
    assert state(hass, "last_sync") != STATE_UNKNOWN
    assert hass.states.get("button.bpw1_5566_measure_blood_pressure") is not None


async def test_first_sync_fires_no_events(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_connect: Any
) -> None:
    """Stored history does not flood automations on the first sync."""
    events = collect_events(hass)
    await setup_and_poll(hass, config_entry)
    await hass.async_block_till_done()
    assert events == []


async def test_readings_persist_across_reload(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_connect: Any,
    hass_storage: dict[str, Any],
) -> None:
    """The latest readings come back from storage without reaching the watch."""
    await setup_and_poll(hass, config_entry)
    assert f"{DOMAIN}.{config_entry.entry_id}" in hass_storage

    mock_connect.side_effect = BleakError("out of range")
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, "systolic") == "126"
    assert state(hass, "blood_oxygen") == "98"


async def test_poll_failure_is_contained(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_connect: Any
) -> None:
    """A failed connection leaves the entry loaded and readings unknown."""
    mock_connect.side_effect = BleakError("connection aborted")
    await setup_and_poll(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.runtime_data.last_poll_successful is False
    assert state(hass, "systolic") == STATE_UNKNOWN


async def test_future_readings_ignored(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    fake_watch: FakeWatch,
    mock_connect: Any,
) -> None:
    """A reading from a watch clock that runs ahead does not become "latest"."""
    from custom_components.wellue_bpw1.protocol import build_frame

    tomorrow = dt_util.now().date().toordinal() + 2
    day = encode_date(type(dt_util.now().date()).fromordinal(tomorrow))
    future = build_frame(
        0x03, 0x19, day + b"\x00\x01" + (3600).to_bytes(4, "big") + bytes([70, 1, 180, 110]), 1
    )
    fake_watch.responses[(0x01, 0x00)] = sync_responses([future])
    await setup_and_poll(hass, config_entry)
    assert state(hass, "systolic") == "126"


async def test_unload_and_remove(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_connect: Any,
    hass_storage: dict[str, Any],
) -> None:
    """Unloading works and removing the entry deletes its saved readings."""
    await setup_and_poll(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED
    await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    assert f"{DOMAIN}.{config_entry.entry_id}" not in hass_storage


async def test_diagnostics(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_connect: Any
) -> None:
    """Diagnostics say whether syncing works, without health data or the address."""
    await setup_and_poll(hass, config_entry)
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diag["last_poll_successful"] is True
    assert set(diag) == {
        "options", "available", "last_poll_successful", "poll_interval_seconds", "data"
    }
    assert set(diag["data"]) == {"last_measured", "steps_date", "battery", "last_sync"}
    assert diag["data"]["last_measured"]["blood_pressure"] is not None
    dumped = json.dumps(diag)
    for leak in ("systolic", "diastolic", "pulse", "steps_today", TITLE, ADDRESS):
        assert leak not in dumped, leak


async def test_options_change_poll_interval(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_connect: Any
) -> None:
    """The sync interval option reaches the coordinator."""
    hass.config_entries.async_update_entry(config_entry, options={"poll_interval": 45})
    with patch("custom_components.wellue_bpw1.coordinator.establish_connection"):
        assert await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.runtime_data.poll_interval.total_seconds() == 45 * 60
