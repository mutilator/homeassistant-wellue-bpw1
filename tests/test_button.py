"""Tests for the measure blood pressure button."""

from __future__ import annotations

from typing import Any

from bleak.exc import BleakError
import pytest

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.wellue_bpw1.const import EVENT_BLOOD_PRESSURE

from .conftest import ACK_START_BP, FakeWatch, setup_and_poll

pytestmark = pytest.mark.usefixtures("enable_bluetooth", "eastern_time")

BUTTON = "button.bpw1_5566_measure_blood_pressure"


async def press(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: BUTTON}, blocking=True
    )


async def test_press_measures_and_fires_event(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    fake_watch: FakeWatch,
    mock_connect: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Pressing starts a measurement, updates the sensors and fires an event."""
    await setup_and_poll(hass, config_entry)
    events: list[Event] = []

    @callback
    def _listener(event: Event) -> None:
        events.append(event)

    hass.bus.async_listen(EVENT_BLOOD_PRESSURE, _listener)
    fake_watch.writes.clear()

    await press(hass)
    await hass.async_block_till_done()

    assert fake_watch.commands() == [(0x00, 0x00), (0x09, 0x00), (0x02, 0x08), (0x06, 0x05)]
    assert hass.states.get("sensor.bpw1_5566_systolic").state == "131"
    assert hass.states.get("sensor.bpw1_5566_diastolic").state == "85"
    assert hass.states.get("sensor.bpw1_5566_pulse").state == "77"
    assert len(events) == 1
    data = events[0].data
    assert (data["systolic"], data["diastolic"], data["pulse"]) == (131, 85, 77)
    assert data["measured_at"] == "2026-01-21T19:45:10-05:00"
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), config_entry.entry_id)
    assert data["device_id"] == device.id
    # No deprecated device-registry lookup (removed in Home Assistant 2027.8).
    assert "is deprecated" not in caplog.text


async def test_press_without_result(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    fake_watch: FakeWatch,
    mock_connect: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No result from the watch is reported to the user."""
    monkeypatch.setattr("custom_components.wellue_bpw1.coordinator.MEASURE_TIMEOUT", 0.3)
    await setup_and_poll(hass, config_entry)
    fake_watch.responses[(0x06, 0x05)] = [ACK_START_BP]
    with pytest.raises(HomeAssistantError) as err:
        await press(hass)
    assert err.value.translation_key == "no_result"


async def test_press_connection_error(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_connect: Any
) -> None:
    """A connection failure is reported to the user."""
    await setup_and_poll(hass, config_entry)
    mock_connect.side_effect = BleakError("connection aborted")
    with pytest.raises(HomeAssistantError) as err:
        await press(hass)
    assert err.value.translation_key == "measure_failed"


async def test_measure_out_of_range(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_connect: Any
) -> None:
    """Without a recent advertisement the watch is reported out of range."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(HomeAssistantError) as err:
        await config_entry.runtime_data.async_measure_blood_pressure()
    assert err.value.translation_key == "not_in_range"
