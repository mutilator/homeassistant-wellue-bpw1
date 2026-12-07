"""Sensors for the Wellue BPW1 integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfPressure
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util

from .coordinator import BPW1ConfigEntry, BPW1Coordinator, BPW1Data
from .entity import BPW1Entity

UNIT_BPM = "bpm"
UNIT_STEPS = "steps"


@dataclass(frozen=True, kw_only=True)
class BPW1SensorEntityDescription(SensorEntityDescription):
    """Describes a BPW1 sensor."""

    value_fn: Callable[[BPW1Data], StateType | datetime]
    attrs_fn: Callable[[BPW1Data], dict[str, Any] | None] | None = None
    # Readings are facts about the past: keep showing the last one while the
    # watch is out of range. Live values (battery, steps) go unavailable instead.
    keeps_last_value: bool = True


def _steps_today(data: BPW1Data) -> int | None:
    if data.steps_date != dt_util.now().date():
        return None
    return data.steps_today


SENSORS: tuple[BPW1SensorEntityDescription, ...] = (
    BPW1SensorEntityDescription(
        key="systolic",
        translation_key="systolic",
        native_unit_of_measurement=UnitOfPressure.MMHG,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.blood_pressure.systolic if d.blood_pressure else None,
    ),
    BPW1SensorEntityDescription(
        key="diastolic",
        translation_key="diastolic",
        native_unit_of_measurement=UnitOfPressure.MMHG,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.blood_pressure.diastolic if d.blood_pressure else None,
    ),
    BPW1SensorEntityDescription(
        key="pulse",
        translation_key="pulse",
        native_unit_of_measurement=UNIT_BPM,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.blood_pressure.pulse if d.blood_pressure else None,
    ),
    BPW1SensorEntityDescription(
        key="last_measurement",
        translation_key="last_measurement",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda d: d.blood_pressure.time if d.blood_pressure else None,
        attrs_fn=lambda d: (
            {"started_on_watch": d.blood_pressure.started_on_watch}
            if d.blood_pressure
            else None
        ),
    ),
    BPW1SensorEntityDescription(
        key="heart_rate",
        translation_key="heart_rate",
        native_unit_of_measurement=UNIT_BPM,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.heart_rate.value if d.heart_rate else None,
        attrs_fn=lambda d: (
            {"measured_at": d.heart_rate.time.isoformat()} if d.heart_rate else None
        ),
    ),
    BPW1SensorEntityDescription(
        key="spo2",
        translation_key="spo2",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.spo2.value if d.spo2 else None,
        attrs_fn=lambda d: {"measured_at": d.spo2.time.isoformat()} if d.spo2 else None,
    ),
    BPW1SensorEntityDescription(
        key="steps_today",
        translation_key="steps_today",
        native_unit_of_measurement=UNIT_STEPS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=_steps_today,
        keeps_last_value=False,
    ),
    BPW1SensorEntityDescription(
        key="battery",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.battery,
        keeps_last_value=False,
    ),
    BPW1SensorEntityDescription(
        key="last_sync",
        translation_key="last_sync",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.last_sync,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BPW1ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    coordinator = entry.runtime_data
    async_add_entities(BPW1Sensor(coordinator, description) for description in SENSORS)


class BPW1Sensor(BPW1Entity, SensorEntity):
    """A BPW1 sensor."""

    entity_description: BPW1SensorEntityDescription

    def __init__(
        self, coordinator: BPW1Coordinator, description: BPW1SensorEntityDescription
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> StateType | datetime:
        """Return the sensor value."""
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return extra attributes."""
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)

    @property
    def available(self) -> bool:
        """Return if the sensor is available."""
        if self.entity_description.keeps_last_value and self.native_value is not None:
            return True
        return super().available
