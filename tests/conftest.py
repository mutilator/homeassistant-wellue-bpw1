"""Fixtures for Wellue BPW1 tests.

The protocol frames (features report, acks, sync markers, command frames) are
byte-for-byte what a real BPW1 sends (protocol version 1). The health frames
have the exact layout of real captures (sizes, fragmentation, checksums) but
carry made-up readings and dates, and the address is fictional.
"""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from datetime import date
import time
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.bluetooth import (
    generate_advertisement_data,
    generate_ble_device,
    inject_bluetooth_service_info_bleak,
)

from custom_components.wellue_bpw1.const import DOMAIN

ADDRESS = "11:22:33:44:55:66"
TITLE = "BPW1 5566"

h = bytes.fromhex

# --- protocol frames, as captured ---
FEATURES = h(
    "e00024bb000100001f01ff01040000da1e00d820081101005f50000000220483"
    "0000002000020e00"
)
ACK_FEATURES = h("0e000616000100000100")
ACK_TIME_ZONE = h("0e00061f090100000100")
ACK_SET_TIME = h("0e000620020108000100")
SYNC_START = h("e00006ec010102000101")
ACK_SYNC = h("0e000617010100000100")
SYNC_END = h("e00006ed010103000101")
ACK_START_BP = h("0e000621060105000100")

# --- health frames: real layout, made-up readings ---
SLEEP = h("e0000d9404011000083435000105a0007b")
# 2026-01-21, 9 blood pressure + pulse records, split over two notifications
# like the watch does. Latest: 08:00:00, 126/82, pulse 74, scheduled.
BP_HR_DAY2 = [
    h(
        "e000510d030119004c3435000900000e104201744b000020df4500784e00002a30400170"
        "4800002b844300754c000038404101724a000046504401774d0000546047017b50000062"
        "7049017d51000070"
    ),
    h("804a017e52"),
]
# 2026-01-20, 5 records, all started from the watch menu
BP_HR_DAY1 = h(
    "e00031ba030119002c34340005000082144600764c000082e64800794f0000b22a440062"
    "3a0000fe794b007c5100012e584700774d"
)
HR_DAY2 = h("e0001158030100000c343500010000396c00000048")  # 04:05:00, 72 bpm
SPO2_DAY1 = h("e0001146030102000c343400010001433400000062")  # 22:59:00, 98 %
# 2026-01-21 hourly steps: 24 x 12-byte records, 2234 steps. The 301-byte frame
# arrives as four notifications of 80, 80, 80 and 61 bytes, as the watch sends it.
_STEPS_FRAME = h(
    "e00129e70401010124343500180000000000000000000000000000000000000000000000"
    "000000000000000000000000000000000000000000000000000000000000000000000000"
    "00000000000000000000000000000000000000000000000000000000d200000093000000"
    "08000001c70000013e000000120000007800000054000000040000000000000000000000"
    "000000000000000000000000000000017c0000010a0000000f0000005f00000042000000"
    "030000000000000000000000000000000000000000000000000000000000000000000000"
    "0000000280000001c000000019000000e6000000a1000000090000006800000048000000"
    "040000000000000000000000000000000000000000000000000000000000000000000000"
    "00000000000000000000000000"
)
STEPS_DAY2 = [_STEPS_FRAME[i : i + 80] for i in range(0, len(_STEPS_FRAME), 80)]
# Pushed ~35 s after the start command: 2026-01-21 19:45:10, 131/85, pulse 77
BP_RESULT = h("e0001186030119000c34350001000115c64d018355")


def encode_date(day: date) -> bytes:
    """Encode a date the way the watch does."""
    y = day.year - 2000
    return bytes([(y << 1) | (day.month >> 3), ((day.month & 7) << 5) | day.day])


async def setup_and_poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set the entry up and let one advertisement trigger a poll."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inject_bluetooth_service_info_bleak(hass, service_info())
    await hass.async_block_till_done(wait_background_tasks=True)


def build_steps_frame(day_bytes: bytes, hourly: list[int]) -> bytes:
    """Build a CMD_SPORT hourly frame like the watch sends (12 bytes per hour)."""
    from custom_components.wellue_bpw1.protocol import build_frame

    data = day_bytes + len(hourly).to_bytes(2, "big")
    for steps in hourly:
        data += steps.to_bytes(4, "big") + bytes(8)
    return build_frame(0x04, 0x01, data, version=1)


def sync_responses(extra: list[bytes] | None = None) -> list[bytes]:
    """What the watch sends after a "sync all" command."""
    return [
        SYNC_START,
        ACK_SYNC,
        *(extra or []),
        BP_HR_DAY1,
        *BP_HR_DAY2,
        HR_DAY2,
        SPO2_DAY1,
        SYNC_END,
        SLEEP,
        SYNC_END,
    ]


class FakeWatch:
    """A bleak-like client that answers commands with captured notifications."""

    def __init__(self, responses: dict[tuple[int, int], list[Any]] | None = None) -> None:
        """Map (cmd, key) to the notifications sent in reply.

        An item may be bytes, or a (delay_seconds, bytes) tuple.
        """
        self.responses: dict[tuple[int, int], list[Any]] = {
            (0x00, 0x00): [FEATURES, ACK_FEATURES],
            (0x09, 0x00): [ACK_TIME_ZONE],
            (0x02, 0x08): [ACK_SET_TIME],
            (0x01, 0x00): sync_responses(),
            (0x06, 0x05): [ACK_START_BP, (0.05, BP_RESULT)],
        }
        if responses:
            self.responses.update(responses)
        self.writes: list[bytes] = []
        self.responses_used: list[tuple[int, int]] = []
        self.disconnected = False
        self.battery = 87
        self._callback: Any = None

    async def start_notify(self, _uuid: Any, callback: Any) -> None:
        """Subscribe."""
        self._callback = callback

    async def write_gatt_char(self, _uuid: Any, data: bytes, response: bool | None = None) -> None:
        """Record the write and schedule the reply."""
        assert response is False, "the watch needs write-without-response"
        data = bytes(data)
        self.writes.append(data)
        if data[0] != 0xE0:
            return
        key = (data[4], data[6])
        self.responses_used.append(key)
        loop = asyncio.get_running_loop()
        delay = 0.0
        for item in self.responses.get(key, []):
            if isinstance(item, tuple):
                delay, chunk = item
            else:
                chunk = item
            loop.call_later(delay, self._callback, None, bytearray(chunk))

    async def read_gatt_char(self, _uuid: Any) -> bytearray:
        """Read the battery level."""
        return bytearray([self.battery])

    async def disconnect(self) -> None:
        """Disconnect."""
        self.disconnected = True

    def commands(self) -> list[tuple[int, int]]:
        """(cmd, key) of every command written."""
        return [(w[4], w[6]) for w in self.writes if w[0] == 0xE0]


def service_info(address: str = ADDRESS, name: str = "BPW1") -> BluetoothServiceInfoBleak:
    """A BPW1 advertisement as seen now."""
    return BluetoothServiceInfoBleak(
        name=name,
        address=address,
        device=generate_ble_device(address=address, name=name),
        rssi=-70,
        manufacturer_data={0x314C: h("1122334455664d57")},
        service_data={},
        service_uuids=[],
        source="local",
        advertisement=generate_advertisement_data(local_name=name),
        connectable=True,
        time=time.monotonic(),
        tx_power=-127,
    )


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


@pytest.fixture
async def eastern_time(hass: HomeAssistant) -> None:
    """Run in a fixed time zone (US Eastern)."""
    await hass.config.async_set_time_zone("America/New_York")


@pytest.fixture
def fake_watch() -> FakeWatch:
    """A fresh fake watch."""
    return FakeWatch()


@pytest.fixture
def mock_connect(fake_watch: FakeWatch) -> Generator[Any]:
    """Make the coordinator connect to the fake watch."""
    with patch(
        "custom_components.wellue_bpw1.coordinator.establish_connection",
        return_value=fake_watch,
    ) as mock:
        yield mock


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A config entry for the watch."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=ADDRESS, title=TITLE, data={CONF_ADDRESS: ADDRESS}
    )
    entry.add_to_hass(hass)
    return entry
