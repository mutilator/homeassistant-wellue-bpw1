"""Diagnostics for the Wellue BPW1 integration."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import BPW1ConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BPW1ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    return {
        "entry": {"title": entry.title, "options": dict(entry.options)},
        "available": coordinator.available,
        "last_poll_successful": coordinator.last_poll_successful,
        "poll_interval_seconds": coordinator.poll_interval.total_seconds(),
        "data": asdict(coordinator.data),
    }
