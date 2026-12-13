"""Coordinator for the Wellue BPW1 integration.

The watch is polled over an active Bluetooth connection, but only while it is
advertising, so a watch that leaves the house costs nothing. The latest
readings are persisted so they survive restarts and periods out of range.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging
from typing import Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.active_update_coordinator import (
    ActiveBluetoothDataUpdateCoordinator,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .client import BPW1Error, BPW1Session
from .const import (
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL_MINUTES,
    DOMAIN,
    EVENT_BLOOD_PRESSURE,
    MAX_FUTURE_SKEW_SECONDS,
    MEASURE_TIMEOUT,
    MODEL,
    STORAGE_VERSION,
)
from .protocol import BPReading, SyncResult, ValueReading

_LOGGER = logging.getLogger(__name__)

# After a failed poll, try again on the next advertisement this many seconds later.
RETRY_AFTER_FAILURE = 60

type BPW1ConfigEntry = ConfigEntry[BPW1Coordinator]


@dataclass
class BPW1Data:
    """The latest known readings."""

    blood_pressure: BPReading | None = None
    heart_rate: ValueReading | None = None
    spo2: ValueReading | None = None
    steps_today: int | None = None
    steps_date: date | None = None
    battery: int | None = None
    last_sync: datetime | None = None


def _latest[T: (BPReading, ValueReading)](current: T | None, new: list[T]) -> T | None:
    candidates = [r for r in (current, *new) if r is not None]
    return max(candidates, key=lambda r: r.time) if candidates else None


def _dt(value: str | None) -> datetime | None:
    return dt_util.parse_datetime(value) if value else None


def _bp_to_dict(r: BPReading | None) -> dict[str, Any] | None:
    if r is None:
        return None
    return {
        "time": r.time.isoformat(),
        "systolic": r.systolic,
        "diastolic": r.diastolic,
        "pulse": r.pulse,
        "started_on_watch": r.started_on_watch,
    }


def _value_to_dict(r: ValueReading | None) -> dict[str, Any] | None:
    return None if r is None else {"time": r.time.isoformat(), "value": r.value}


def _bp_from_dict(d: dict[str, Any] | None) -> BPReading | None:
    if not d or not (when := _dt(d.get("time"))):
        return None
    return BPReading(
        when, d["systolic"], d["diastolic"], d.get("pulse"), d.get("started_on_watch")
    )


def _value_from_dict(d: dict[str, Any] | None) -> ValueReading | None:
    if not d or not (when := _dt(d.get("time"))):
        return None
    return ValueReading(when, d["value"])


class BPW1Coordinator(ActiveBluetoothDataUpdateCoordinator[BPW1Data]):
    """Poll the watch while it is in range and keep the latest readings."""

    def __init__(self, hass: HomeAssistant, entry: BPW1ConfigEntry) -> None:
        """Initialize the coordinator."""
        assert entry.unique_id is not None
        super().__init__(
            hass,
            _LOGGER,
            address=entry.unique_id,
            mode=bluetooth.BluetoothScanningMode.ACTIVE,
            needs_poll_method=self._needs_poll,
            poll_method=self._async_poll_watch,
            connectable=True,
        )
        self.config_entry = entry
        self.data = BPW1Data()
        self.poll_interval = timedelta(
            minutes=int(
                entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL_MINUTES)
            )
        )
        self._lock = asyncio.Lock()
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        # Until the first full history download, every stored reading looks
        # "new"; events are held back until then so automations aren't flooded.
        self._history_seen = False

    # ---------- persistence ----------
    async def async_load(self) -> None:
        """Restore the latest readings saved by a previous run."""
        if not (stored := await self._store.async_load()):
            return
        self._history_seen = bool(stored.get("history_seen"))
        steps_date = stored.get("steps_date")
        self.data = BPW1Data(
            blood_pressure=_bp_from_dict(stored.get("blood_pressure")),
            heart_rate=_value_from_dict(stored.get("heart_rate")),
            spo2=_value_from_dict(stored.get("spo2")),
            steps_today=stored.get("steps_today"),
            steps_date=date.fromisoformat(steps_date) if steps_date else None,
            battery=stored.get("battery"),
            last_sync=_dt(stored.get("last_sync")),
        )

    async def _async_save(self) -> None:
        d = self.data
        await self._store.async_save(
            {
                "history_seen": self._history_seen,
                "blood_pressure": _bp_to_dict(d.blood_pressure),
                "heart_rate": _value_to_dict(d.heart_rate),
                "spo2": _value_to_dict(d.spo2),
                "steps_today": d.steps_today,
                "steps_date": d.steps_date.isoformat() if d.steps_date else None,
                "battery": d.battery,
                "last_sync": d.last_sync.isoformat() if d.last_sync else None,
            }
        )

    @staticmethod
    async def async_remove_store(hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Delete the saved readings of a removed entry."""
        await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()

    # ---------- polling ----------
    def _needs_poll(
        self,
        service_info: bluetooth.BluetoothServiceInfoBleak,
        seconds_since_last_poll: float | None,
    ) -> bool:
        if self.hass.state is not CoreState.running or self._lock.locked():
            return False
        interval = (
            self.poll_interval.total_seconds()
            if self.last_poll_successful
            else RETRY_AFTER_FAILURE
        )
        if seconds_since_last_poll is not None and seconds_since_last_poll < interval:
            return False
        return (
            bluetooth.async_ble_device_from_address(
                self.hass, service_info.device.address, connectable=True
            )
            is not None
        )

    async def _async_run[T](
        self, action: Callable[[BPW1Session], Awaitable[T]]
    ) -> tuple[T, int | None]:
        """Connect, set the watch clock, run `action`, read the battery, disconnect."""
        ble_device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if ble_device is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_in_range"
            )
        client = await establish_connection(
            BleakClientWithServiceCache,
            ble_device,
            ble_device.name or MODEL,
            max_attempts=3,
        )
        try:
            session = BPW1Session(client, dt_util.get_default_time_zone())
            await session.start()
            # The watch keeps time poorly and records readings in local wall-clock
            # time, so its clock is set on every connection, as the phone app does.
            await session.set_clock(dt_util.now())
            result = await action(session)
            try:
                battery: int | None = await session.battery()
            except BleakError:
                battery = None
            return result, battery
        finally:
            await client.disconnect()

    async def _async_poll_watch(
        self, service_info: bluetooth.BluetoothServiceInfoBleak
    ) -> BPW1Data:
        async with self._lock:
            try:
                result, battery = await self._async_run(lambda s: s.sync())
            except (BPW1Error, TimeoutError, HomeAssistantError) as err:
                # The base class logs BleakError once, without a traceback.
                raise BleakError(str(err)) from err
        self._merge(result, battery, from_history=True)
        await self._async_save()
        return self.data

    async def async_measure_blood_pressure(self) -> BPReading:
        """Start a cuff measurement on the wearer's wrist and wait for the result."""
        async with self._lock:
            try:
                reading, battery = await self._async_run(
                    lambda s: s.measure_blood_pressure(MEASURE_TIMEOUT)
                )
            except (BleakError, BPW1Error, TimeoutError) as err:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="measure_failed",
                    translation_placeholders={"error": str(err) or type(err).__name__},
                ) from err
        if reading is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="no_result"
            )
        self._merge(SyncResult(blood_pressure=[reading]), battery, from_history=False)
        await self._async_save()
        self.async_update_listeners()
        return reading

    # ---------- merging ----------
    def _merge(
        self, result: SyncResult, battery: int | None, *, from_history: bool
    ) -> None:
        now = dt_util.now()
        limit = now + timedelta(seconds=MAX_FUTURE_SKEW_SECONDS)
        old = self.data

        bp = [r for r in result.blood_pressure if r.time <= limit]
        if self._history_seen or not from_history:
            for reading in bp:
                if old.blood_pressure is None or reading.time > old.blood_pressure.time:
                    self._fire_bp_event(reading)

        today = now.date()
        steps = result.hourly_steps.get(today)
        if steps is not None:
            steps_today, steps_date = sum(steps), today
        else:
            steps_today, steps_date = old.steps_today, old.steps_date

        self.data = BPW1Data(
            blood_pressure=_latest(old.blood_pressure, bp),
            heart_rate=_latest(
                old.heart_rate, [r for r in result.heart_rate if r.time <= limit]
            ),
            spo2=_latest(old.spo2, [r for r in result.spo2 if r.time <= limit]),
            steps_today=steps_today,
            steps_date=steps_date,
            battery=battery if battery is not None else old.battery,
            last_sync=now if from_history else old.last_sync,
        )
        if from_history:
            self._history_seen = True

    def _fire_bp_event(self, reading: BPReading) -> None:
        # The entry has exactly one device. Looking it up by connection
        # (device_registry.async_get_device) is deprecated since 2026.11 and
        # stops working in 2027.8.
        devices = dr.async_entries_for_config_entry(
            dr.async_get(self.hass), self.config_entry.entry_id
        )
        device = devices[0] if devices else None
        self.hass.bus.async_fire(
            EVENT_BLOOD_PRESSURE,
            {
                "device_id": device.id if device else None,
                "address": self.address,
                "systolic": reading.systolic,
                "diastolic": reading.diastolic,
                "pulse": reading.pulse,
                "measured_at": reading.time.isoformat(),
                "started_on_watch": reading.started_on_watch,
            },
        )
