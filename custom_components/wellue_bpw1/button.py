"""Buttons for the Wellue BPW1 integration."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import BPW1ConfigEntry, BPW1Coordinator
from .entity import BPW1Entity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BPW1ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the buttons."""
    async_add_entities([BPW1MeasureButton(entry.runtime_data)])


class BPW1MeasureButton(BPW1Entity, ButtonEntity):
    """Start a blood pressure measurement (inflates the cuff on the wearer's wrist)."""

    _attr_translation_key = "measure_blood_pressure"

    def __init__(self, coordinator: BPW1Coordinator) -> None:
        """Initialize the button."""
        super().__init__(coordinator, "measure_blood_pressure")

    async def async_press(self) -> None:
        """Measure and wait for the result (about 35 seconds)."""
        await self.coordinator.async_measure_blood_pressure()
