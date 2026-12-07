"""Async session with a connected BPW1, over any bleak-compatible client."""

from __future__ import annotations

import asyncio
from datetime import datetime, tzinfo
import logging
import time
from typing import Any, Protocol

from .protocol import (
    BATTERY_UUID,
    CMD_CONTROL,
    CMD_FEATURES,
    CMD_HEALTH,
    CMD_SETTINGS,
    CMD_SYNC,
    CMD_TIME_ZONE,
    KEY_HEALTH_BP,
    KEY_HEALTH_BP_HR,
    KEY_SET_TIME,
    KEY_START_BP,
    KEY_SYNC_ALL,
    KEY_SYNC_END,
    NOTIFY_UUID,
    WRITE_UUID,
    BPReading,
    FrameAssembler,
    SyncResult,
    build_ack,
    build_frame,
    parse_frames,
    parse_health_frame,
    set_time_payload,
    time_zone_payload,
)

_LOGGER = logging.getLogger(__name__)

QUIET_TIMEOUT = 2.0
SYNC_TIMEOUT = 60.0


class BPW1Error(Exception):
    """The watch did not answer as expected."""


class GattClient(Protocol):
    """The subset of BleakClient the session uses."""

    async def start_notify(self, char_specifier: Any, callback: Any) -> None:
        """Subscribe to notifications."""

    async def write_gatt_char(
        self, char_specifier: Any, data: bytes, response: bool | None = None
    ) -> None:
        """Write a characteristic."""

    async def read_gatt_char(self, char_specifier: Any) -> bytearray:
        """Read a characteristic."""


class BPW1Session:
    """Talk to one connected watch. Call start() first."""

    def __init__(self, client: GattClient, tz: tzinfo) -> None:
        """Wrap a connected client."""
        self._client = client
        self._tz = tz
        self._assembler = FrameAssembler()
        self._queue: asyncio.Queue[tuple[str, bytes]] = asyncio.Queue()
        self.version = 0
        self.features: bytes = b""

    def _on_notify(self, _sender: Any, data: bytearray) -> None:
        _LOGGER.debug("<< %s", data.hex())
        for item in self._assembler.feed(bytes(data), time.monotonic()):
            self._queue.put_nowait(item)

    async def _write(self, payload: bytes) -> None:
        _LOGGER.debug(">> %s", payload.hex())
        await self._client.write_gatt_char(WRITE_UUID, payload, response=False)

    async def _next(self, timeout: float) -> tuple[str, bytes] | None:
        try:
            return await asyncio.wait_for(self._queue.get(), max(timeout, 0.01))
        except asyncio.TimeoutError:  # an alias of TimeoutError on 3.11+
            return None

    async def _handle_frame(self, frame: bytes) -> None:
        if frame[4] == CMD_FEATURES:
            self.version = frame[5]
            self.features = frame
        await self._write(build_ack(frame[4], frame[6], self.version))

    async def request(
        self, cmd: int, key: int, data: bytes = b"", *, quiet: float = QUIET_TIMEOUT
    ) -> list[bytes]:
        """Send a command; ack and return every data frame until the link goes quiet."""
        await self._write(build_frame(cmd, key, data, self.version))
        frames: list[bytes] = []
        while (item := await self._next(quiet)) is not None:
            kind, frame = item
            if kind == "frame":
                await self._handle_frame(frame)
                frames.append(frame)
        return frames

    async def start(self) -> None:
        """Subscribe and read the feature report, which sets the protocol version."""
        await self._client.start_notify(NOTIFY_UUID, self._on_notify)
        frames = await self.request(CMD_FEATURES, 0x00, b"\x00", quiet=1.5)
        if not any(f[4] == CMD_FEATURES for f in frames):
            raise BPW1Error("No feature report from the watch")

    async def battery(self) -> int:
        """Read the standard battery level characteristic."""
        return (await self._client.read_gatt_char(BATTERY_UUID))[0]

    async def set_clock(self, now: datetime) -> None:
        """Set the watch's time zone and local time. `now` must be timezone-aware."""
        await self.request(CMD_TIME_ZONE, 0x00, time_zone_payload(now), quiet=1.0)
        await self.request(CMD_SETTINGS, KEY_SET_TIME, set_time_payload(now), quiet=1.0)

    async def sync(self) -> SyncResult:
        """Download all stored history (the watch keeps it; syncing does not erase it)."""
        await self._write(build_frame(CMD_SYNC, KEY_SYNC_ALL, b"\x01", self.version))
        frames: list[bytes] = []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SYNC_TIMEOUT
        ended = False
        while (remaining := deadline - loop.time()) > 0:
            item = await self._next(min(QUIET_TIMEOUT if ended else remaining, remaining))
            if item is None:
                if ended:
                    break
                continue
            kind, frame = item
            if kind != "frame":
                continue
            await self._handle_frame(frame)
            frames.append(frame)
            if frame[4] == CMD_SYNC and frame[6] == KEY_SYNC_END:
                # A second, shorter batch (sleep data) can follow the end marker.
                ended = True
        if not ended:
            raise BPW1Error("History sync did not finish")
        return parse_frames(frames, self._tz)

    async def measure_blood_pressure(self, timeout: float) -> BPReading | None:
        """Start a cuff measurement and wait for the watch to push the result.

        This inflates the cuff on the wearer's wrist. The result arrives roughly
        35 seconds later as an unsolicited health frame.
        """
        await self._write(build_frame(CMD_CONTROL, KEY_START_BP, b"\x01", self.version))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while (remaining := deadline - loop.time()) > 0:
            item = await self._next(remaining)
            if item is None:
                break
            kind, frame = item
            if kind == "ack":
                if frame[4] == CMD_CONTROL and len(frame) > 9 and frame[9] != 0:
                    raise BPW1Error(f"Watch refused to start a measurement ({frame[9]})")
                continue
            await self._handle_frame(frame)
            if frame[4] == CMD_HEALTH and frame[6] in (KEY_HEALTH_BP, KEY_HEALTH_BP_HR):
                readings = parse_health_frame(frame, self._tz).blood_pressure
                if readings:
                    return max(readings, key=lambda r: r.time)
        return None
