"""Wire protocol for the Wellue BPW1 watch.

The watch speaks the MasWear protocol (the MasWear phone app, by Shenzhen
United Power), not the protocol of Wellue's own Lepu SDK. This module is pure
Python with no Home Assistant or bleak imports so the command-line tool in
``scripts/`` can share it.

Frame layout (both directions)::

    E0 | len_hi len_lo | sum | cmd | ver | key | dlen_hi dlen_lo | data

``len`` is ``dlen + 5`` and ``sum`` is the low byte of the sum of every other
byte in the frame. Frames longer than the ATT MTU arrive split over several
notifications. Every data frame is acknowledged with::

    0E 00 06 | sum | cmd | ver | key | 00 01 | status
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo

SERVICE_UUID = "81eea001-e735-49ec-8a11-7e32cae1e14e"
NOTIFY_UUID = "81eea002-e735-49ec-8a11-7e32cae1e14e"
# Writes must be write-without-response: a write request is acted on but the
# watch answers it with ATT error 0x01 (Invalid Handle).
WRITE_UUID = "81eea003-e735-49ec-8a11-7e32cae1e14e"
BATTERY_UUID = "00002a19-0000-1000-8000-00805f9b34fb"
# The a149b001-fd80-47c2-a5e1-cb26b44667a7 service is firmware OTA. Never write to it.

FRAME_HEADER = 0xE0
ACK_HEADER = 0x0E

CMD_FEATURES = 0x00
CMD_SYNC = 0x01
CMD_SETTINGS = 0x02
CMD_HEALTH = 0x03
CMD_SPORT = 0x04
CMD_CONTROL = 0x06
CMD_TIME_ZONE = 0x09

KEY_SYNC_ALL = 0x00
KEY_SYNC_TODAY = 0x01
KEY_SYNC_START = 0x02
KEY_SYNC_END = 0x03
KEY_SET_TIME = 0x08
KEY_START_BP = 0x05

KEY_HEALTH_HR = 0x00
KEY_HEALTH_BP = 0x01
KEY_HEALTH_SPO2 = 0x02
KEY_HEALTH_BP_HR = 0x19

KEY_SPORT_HOURLY = 0x01

# Fragments of one frame arrive back to back; a longer gap means a lost fragment.
FRAGMENT_TIMEOUT = 2.0


@dataclass(frozen=True)
class BPReading:
    """One blood pressure measurement."""

    time: datetime
    systolic: int
    diastolic: int
    pulse: int | None = None
    # The watch flags readings it started itself (schedule or app request) with 1
    # and readings started from the watch's own menu with 0.
    started_on_watch: bool | None = None


@dataclass(frozen=True)
class ValueReading:
    """One heart rate or SpO2 measurement."""

    time: datetime
    value: int


@dataclass
class SyncResult:
    """Everything one history sync returned."""

    blood_pressure: list[BPReading] = field(default_factory=list)
    heart_rate: list[ValueReading] = field(default_factory=list)
    spo2: list[ValueReading] = field(default_factory=list)
    hourly_steps: dict[date, list[int]] = field(default_factory=dict)


def _checksum(frame: bytes) -> int:
    return sum(frame) & 0xFF


def _insert_checksum(raw: bytes) -> bytes:
    return raw[:3] + bytes([_checksum(raw)]) + raw[3:]


def build_frame(cmd: int, key: int, data: bytes = b"", version: int = 0) -> bytes:
    """Build a command frame."""
    n = len(data)
    raw = bytes(
        [FRAME_HEADER, (n + 5) >> 8, (n + 5) & 0xFF, cmd, version, key, n >> 8, n & 0xFF]
    )
    return _insert_checksum(raw + data)


def build_ack(cmd: int, key: int, version: int = 0, status: int = 0) -> bytes:
    """Build the acknowledgement for a received data frame."""
    return _insert_checksum(bytes([ACK_HEADER, 0, 6, cmd, version, key, 0, 1, status]))


def frame_valid(frame: bytes) -> bool:
    """Return True if the frame's checksum matches."""
    return len(frame) >= 9 and (sum(frame) - frame[3]) & 0xFF == frame[3]


def frame_payload(frame: bytes) -> bytes:
    """Return the data part of a frame."""
    return frame[9 : 9 + int.from_bytes(frame[7:9], "big")]


class FrameAssembler:
    """Reassemble notifications into frames."""

    def __init__(self) -> None:
        """Start with an empty buffer."""
        self._buf = bytearray()
        self._want = 0
        self._last = 0.0

    def feed(self, chunk: bytes, now: float) -> list[tuple[str, bytes]]:
        """Feed one notification; return completed ("ack" | "frame", bytes) items."""
        if self._buf and now - self._last > FRAGMENT_TIMEOUT:
            self._buf = bytearray()
        self._last = now
        if not self._buf:
            if not chunk:
                return []
            if chunk[0] == ACK_HEADER:
                return [("ack", bytes(chunk))]
            if chunk[0] != FRAME_HEADER or len(chunk) < 3:
                return []
            self._want = (((chunk[1] & 1) << 8) | chunk[2]) + 4
        self._buf.extend(chunk)
        if len(self._buf) < self._want:
            return []
        frame = bytes(self._buf[: self._want])
        self._buf = bytearray()
        return [("frame", frame)] if frame_valid(frame) else []


def time_zone_payload(now: datetime) -> bytes:
    """Payload for CMD_TIME_ZONE: sign byte (1 = west of UTC) and whole hours."""
    offset = now.utcoffset()
    hours = int(offset.total_seconds() / 3600) if offset else 0
    return bytes([0 if hours >= 0 else 1, abs(hours)])


def set_time_payload(now: datetime) -> bytes:
    """Payload for CMD_SETTINGS / KEY_SET_TIME (local wall-clock time, bit packed)."""
    y, mo, d = now.year - 2000, now.month, now.day
    h, mi, s = now.hour, now.minute, now.second
    return bytes(
        [
            ((y << 2) + (mo >> 2)) & 0xFF,
            (((mo & 3) << 6) + (d << 1) + (h >> 4)) & 0xFF,
            (((h & 15) << 4) + (mi >> 2)) & 0xFF,
            (((mi & 3) << 6) + s) & 0xFF,
        ]
    )


def decode_date(b0: int, b1: int) -> date:
    """Decode the watch's two-byte date."""
    return date(2000 + ((b0 & 0x7F) >> 1), ((b0 & 1) << 3) | ((b1 & 0xE0) >> 5), b1 & 0x1F)


def parse_health_frame(frame: bytes, tz: tzinfo) -> SyncResult:
    """Parse one CMD_HEALTH frame.

    Payload: date(2) count(2), then 8-byte records
    ``seconds_since_local_midnight(4) | b4 | b5 | b6 | b7``.
    """
    result = SyncResult()
    data = frame_payload(frame)
    if len(data) < 4:
        return result
    try:
        day = decode_date(data[0], data[1])
    except ValueError:
        return result
    midnight = datetime.combine(day, time(), tzinfo=tz)
    key = frame[6]
    for i in range(int.from_bytes(data[2:4], "big")):
        rec = data[4 + i * 8 : 12 + i * 8]
        if len(rec) < 8:
            break
        when = midnight + timedelta(seconds=int.from_bytes(rec[0:4], "big"))
        if key in (KEY_HEALTH_BP, KEY_HEALTH_BP_HR):
            systolic, diastolic = rec[6], rec[7]
            # Same plausibility filter the MasWear app applies.
            if systolic < 50 or not 30 <= diastolic <= 200:
                continue
            if key == KEY_HEALTH_BP_HR:
                result.blood_pressure.append(
                    BPReading(when, systolic, diastolic, rec[4], rec[5] == 0)
                )
            else:
                result.blood_pressure.append(BPReading(when, systolic, diastolic))
        elif key == KEY_HEALTH_HR and rec[7] >= 30:
            result.heart_rate.append(ValueReading(when, rec[7]))
        elif key == KEY_HEALTH_SPO2 and 0 < rec[7] <= 100:
            result.spo2.append(ValueReading(when, rec[7]))
    return result


def parse_frames(frames: list[bytes], tz: tzinfo) -> SyncResult:
    """Parse every frame of a sync into one de-duplicated, time-sorted result."""
    result = SyncResult()
    for frame in frames:
        cmd, key = frame[4], frame[6]
        if cmd == CMD_HEALTH:
            part = parse_health_frame(frame, tz)
            result.blood_pressure += part.blood_pressure
            result.heart_rate += part.heart_rate
            result.spo2 += part.spo2
        elif cmd == CMD_SPORT and key == KEY_SPORT_HOURLY:
            data = frame_payload(frame)
            if len(data) < 4:
                continue
            try:
                day = decode_date(data[0], data[1])
            except ValueError:
                continue
            count = int.from_bytes(data[2:4], "big")
            result.hourly_steps[day] = [
                int.from_bytes(data[4 + i * 12 : 8 + i * 12], "big")
                for i in range(count)
                if len(data) >= 8 + i * 12
            ]
    result.blood_pressure = sorted(set(result.blood_pressure), key=lambda r: r.time)
    result.heart_rate = sorted(set(result.heart_rate), key=lambda r: r.time)
    result.spo2 = sorted(set(result.spo2), key=lambda r: r.time)
    return result
