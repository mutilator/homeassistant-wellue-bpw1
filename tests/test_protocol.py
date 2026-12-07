"""Tests for the pure protocol module, against bytes captured from a real watch."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from custom_components.wellue_bpw1.protocol import (
    FrameAssembler,
    build_ack,
    build_frame,
    decode_date,
    frame_valid,
    parse_frames,
    parse_health_frame,
    set_time_payload,
    time_zone_payload,
)

from .conftest import (
    BP_HR_DAY1,
    BP_HR_DAY2,
    BP_RESULT,
    FEATURES,
    HR_DAY2,
    SPO2_DAY1,
    STEPS_DAY2,
    h,
)

TZ = ZoneInfo("America/New_York")


def assemble(chunks: list[bytes]) -> list[tuple[str, bytes]]:
    asm = FrameAssembler()
    out: list[tuple[str, bytes]] = []
    for i, chunk in enumerate(chunks):
        out += asm.feed(chunk, now=i * 0.01)
    return out


def test_build_frame_matches_app() -> None:
    """Frames are byte-identical to what the MasWear app sends."""
    assert build_frame(0x00, 0x00, b"\x00", version=0) == h("e00006e7000000000100")
    assert build_frame(0x14, 0x00, b"\x01", version=1) == h("e00006fd140100000101")
    assert build_frame(0x02, 0x06, b"\x01", version=1) == h("e00006f1020106000101")
    assert build_frame(0x01, 0x00, b"\x01", version=1) == h("e00006ea010100000101")


def test_build_ack() -> None:
    """Acks carry the frame's cmd and key."""
    assert build_ack(0x00, 0x00, version=1) == h("0e000616000100000100")
    assert build_ack(0x03, 0x19, version=1) == h("0e000632030119000100")


def test_time_payloads() -> None:
    """Clock payloads match a capture taken at 2026-12-06 20:27:27 EST."""
    now = datetime(2026, 12, 6, 20, 27, 27, tzinfo=TZ)
    assert set_time_payload(now) == h("6b0d46db")
    assert time_zone_payload(now) == h("0105")
    assert build_frame(0x02, 0x08, set_time_payload(now), 1) == h("e000099102010800046b0d46db")
    assert build_frame(0x09, 0x00, time_zone_payload(now), 1) == h("e00007f909010000020105")
    assert time_zone_payload(datetime(2026, 7, 1, tzinfo=ZoneInfo("Europe/Berlin"))) == h("0002")


def test_decode_date() -> None:
    """Two-byte dates decode."""
    assert decode_date(0x34, 0x35) == date(2026, 1, 21)
    assert decode_date(0x35, 0x86) == date(2026, 12, 6)


def test_fixture_frames_have_real_layout() -> None:
    """The made-up health frames keep the sizes and splits of real captures."""
    assert [len(c) for c in BP_HR_DAY2] == [80, 5]
    assert len(BP_HR_DAY1) == 53
    assert [len(c) for c in STEPS_DAY2] == [80, 80, 80, 61]
    for frame in (BP_HR_DAY1, b"".join(BP_HR_DAY2), HR_DAY2, SPO2_DAY1, BP_RESULT, b"".join(STEPS_DAY2)):
        assert frame_valid(frame)


def test_assembler_joins_fragments() -> None:
    """A frame split over notifications is reassembled and checksummed."""
    items = assemble(BP_HR_DAY2)
    assert len(items) == 1
    kind, frame = items[0]
    assert kind == "frame"
    assert frame_valid(frame)
    assert frame == b"".join(BP_HR_DAY2)


def test_assembler_passes_acks_and_drops_corrupt() -> None:
    """Acks pass through; frames with a bad checksum are dropped."""
    assert assemble([h("0e000616000100000100")]) == [("ack", h("0e000616000100000100"))]
    corrupt = bytearray(FEATURES)
    corrupt[-1] ^= 0xFF
    assert assemble([bytes(corrupt)]) == []


def test_assembler_resets_after_lost_fragment() -> None:
    """A stalled partial frame does not swallow the next frame."""
    asm = FrameAssembler()
    assert asm.feed(BP_HR_DAY2[0], now=0.0) == []
    assert asm.feed(HR_DAY2, now=10.0) == [("frame", HR_DAY2)]


def test_parse_bp_with_pulse() -> None:
    """Blood pressure records decode, with pulse and who started them."""
    readings = parse_health_frame(b"".join(BP_HR_DAY2), TZ).blood_pressure
    assert len(readings) == 9
    first, last = readings[0], readings[-1]
    assert first.time == datetime(2026, 1, 21, 1, 0, 0, tzinfo=TZ)
    assert (first.systolic, first.diastolic, first.pulse) == (116, 75, 66)
    assert first.started_on_watch is False
    assert readings[1].started_on_watch is True
    assert last.time == datetime(2026, 1, 21, 8, 0, 0, tzinfo=TZ)
    assert (last.systolic, last.diastolic, last.pulse) == (126, 82, 74)


def test_parse_pushed_result() -> None:
    """The frame pushed after a remote measurement decodes."""
    (reading,) = parse_health_frame(BP_RESULT, TZ).blood_pressure
    assert reading.time == datetime(2026, 1, 21, 19, 45, 10, tzinfo=TZ)
    assert (reading.systolic, reading.diastolic, reading.pulse) == (131, 85, 77)


def test_parse_frames_combines_and_sorts() -> None:
    """A whole sync merges into sorted, de-duplicated lists."""
    frames = [f for _, f in assemble([BP_HR_DAY1, *BP_HR_DAY2, HR_DAY2, SPO2_DAY1, *STEPS_DAY2])]
    frames.append(BP_HR_DAY1)  # the watch may send a day twice
    result = parse_frames(frames, TZ)
    assert len(result.blood_pressure) == 14
    assert result.blood_pressure == sorted(result.blood_pressure, key=lambda r: r.time)
    assert [r.value for r in result.heart_rate] == [72]
    assert result.heart_rate[0].time == datetime(2026, 1, 21, 4, 5, 0, tzinfo=TZ)
    assert [r.value for r in result.spo2] == [98]
    steps = result.hourly_steps[date(2026, 1, 21)]
    assert len(steps) == 24
    assert sum(steps) == 2234


def test_implausible_bp_is_dropped() -> None:
    """Records outside the app's plausibility window are ignored."""
    data = h("3435") +(1).to_bytes(2, "big") + (3600).to_bytes(4, "big") + bytes([70, 1, 40, 20])
    assert parse_health_frame(build_frame(0x03, 0x19, data, 1), TZ).blood_pressure == []
