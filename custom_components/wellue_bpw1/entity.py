"""Base entity for the Wellue BPW1 integration."""

from __future__ import annotations

from homeassistant.components.bluetooth.passive_update_coordinator import (
    PassiveBluetoothCoordinatorEntity,
)
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo

from .const import MANUFACTURER, MODEL
from .coordinator import BPW1Coordinator


class BPW1Entity(PassiveBluetoothCoordinatorEntity[BPW1Coordinator]):
    """An entity of one watch."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: BPW1Coordinator, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_{key}"
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=coordinator.config_entry.title,
        )
