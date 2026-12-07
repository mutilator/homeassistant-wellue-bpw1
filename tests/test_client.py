"""Tests for the async session, driven by the fake watch."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.wellue_bpw1.client import BPW1Error, BPW1Session

from .conftest import FakeWatch, h

TZ = ZoneInfo("America/New_York")


async def test_start_learns_version_and_acks() -> None:
    """start() reads the feature report, adopts its version, and acks it."""
    watch = FakeWatch()
    session = BPW1Session(watch, TZ)
    await session.start()
    assert session.version == 1
    assert watch.writes[0] == h("e00006e7000000000100")
    assert watch.writes[1] == h("0e000616000100000100")


async def test_start_fails_without_features() -> None:
    """A watch that never answers is reported."""
    watch = FakeWatch({(0x00, 0x00): []})
    with pytest.raises(BPW1Error):
        await BPW1Session(watch, TZ).start()


async def test_set_clock() -> None:
    """The clock is set with the time zone first, then local time."""
    watch = FakeWatch()
    session = BPW1Session(watch, TZ)
    await session.start()
    await session.set_clock(datetime(2026, 12, 6, 20, 27, 27, tzinfo=TZ))
    assert h("e00007f909010000020105") in watch.writes
    assert h("e000099102010800046b0d46db") in watch.writes
    assert watch.commands()[-2:] == [(0x09, 0x00), (0x02, 0x08)]


async def test_sync_reads_history_and_acks_every_frame() -> None:
    """A sync returns all readings and acks each data frame."""
    watch = FakeWatch()
    session = BPW1Session(watch, TZ)
    await session.start()
    result = await session.sync()
    assert len(result.blood_pressure) == 14
    assert len(result.heart_rate) == 1
    assert len(result.spo2) == 1
    acks = [w for w in watch.writes if w[0] == 0x0E]
    # features + start + 2 BP days + HR + SpO2 + end + sleep + end
    assert len(acks) == 9


async def test_sync_without_end_marker_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """A sync that never finishes raises instead of returning partial data."""
    monkeypatch.setattr("custom_components.wellue_bpw1.client.SYNC_TIMEOUT", 0.3)
    watch = FakeWatch({(0x01, 0x00): [h("e00006ec010102000101")]})
    session = BPW1Session(watch, TZ)
    await session.start()
    with pytest.raises(BPW1Error):
        await session.sync()


async def test_measure_returns_pushed_result() -> None:
    """A measurement returns the reading the watch pushes afterwards."""
    watch = FakeWatch()
    session = BPW1Session(watch, TZ)
    await session.start()
    reading = await session.measure_blood_pressure(timeout=2)
    assert reading is not None
    assert (reading.systolic, reading.diastolic, reading.pulse) == (131, 85, 77)
    assert reading.time == datetime(2026, 1, 21, 19, 45, 10, tzinfo=TZ)
    assert (0x06, 0x05) in watch.commands()


async def test_measure_times_out() -> None:
    """No pushed result within the timeout returns None."""
    watch = FakeWatch({(0x06, 0x05): [h("0e000621060105000100")]})
    session = BPW1Session(watch, TZ)
    await session.start()
    assert await session.measure_blood_pressure(timeout=0.3) is None


async def test_measure_refused() -> None:
    """A non-zero ack status is an error."""
    watch = FakeWatch({(0x06, 0x05): [h("0e000622060105000101")]})
    session = BPW1Session(watch, TZ)
    await session.start()
    with pytest.raises(BPW1Error):
        await session.measure_blood_pressure(timeout=1)
