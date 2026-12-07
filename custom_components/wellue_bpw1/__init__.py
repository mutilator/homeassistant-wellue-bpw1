"""The Wellue BPW1 integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import BPW1ConfigEntry, BPW1Coordinator

PLATFORMS: list[Platform] = [Platform.BUTTON, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: BPW1ConfigEntry) -> bool:
    """Set up a watch from a config entry."""
    coordinator = BPW1Coordinator(hass, entry)
    await coordinator.async_load()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Start listening only after the entities exist, so the first poll's
    # update reaches them.
    entry.async_on_unload(coordinator.async_start())
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BPW1ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: BPW1ConfigEntry) -> None:
    """Delete saved readings when the entry is removed."""
    await BPW1Coordinator.async_remove_store(hass, entry)
