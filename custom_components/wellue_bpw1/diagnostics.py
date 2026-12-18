"""Diagnostics for the Wellue BPW1 integration.

Diagnostics files get attached to public issues, so they hold no health data:
no reading values and no step count. They also leave out the entry title,
which carries the last two bytes of the watch's Bluetooth address and may
have been renamed to a person's name. What remains is enough to see whether
syncing works: options, times, battery.
"""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import BPW1ConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BPW1ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "options": dict(entry.options),
        "available": coordinator.available,
        "last_poll_successful": coordinator.last_poll_successful,
        "poll_interval_seconds": coordinator.poll_interval.total_seconds(),
        "data": {
            # When each kind was last measured, without the measured values.
            "last_measured": {
                kind: reading.time.isoformat() if reading else None
                for kind, reading in (
                    ("blood_pressure", data.blood_pressure),
                    ("heart_rate", data.heart_rate),
                    ("spo2", data.spo2),
                )
            },
            "steps_date": data.steps_date.isoformat() if data.steps_date else None,
            "battery": data.battery,
            "last_sync": data.last_sync.isoformat() if data.last_sync else None,
        },
    }
