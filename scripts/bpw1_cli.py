"""Talk to a Wellue BPW1 from any Linux machine with bleak (e.g. a Raspberry Pi).

Uses the integration's own protocol and client modules, without importing
Home Assistant, so what works here works in the integration.

    pip install bleak
    python scripts/bpw1_cli.py ADDRESS [--set-time] [--measure-bp] [-v]

ADDRESS is the watch's Bluetooth address (e.g. from `bluetoothctl scan on`,
where it shows up named BPW1). Needs this file's folder layout: scripts/ next
to custom_components/wellue_bpw1/.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import importlib
import logging
from pathlib import Path
import sys
import types

COMPONENT = Path(__file__).resolve().parent.parent / "custom_components" / "wellue_bpw1"


def load_client_module() -> types.ModuleType:
    """Import client.py and protocol.py as a package, skipping the HA __init__."""
    package = types.ModuleType("bpw1lib")
    package.__path__ = [str(COMPONENT)]
    sys.modules["bpw1lib"] = package
    return importlib.import_module("bpw1lib.client")


async def run(args: argparse.Namespace) -> None:
    from bleak import BleakClient, BleakScanner

    client_mod = load_client_module()
    device = await BleakScanner.find_device_by_address(args.address, timeout=30)
    if device is None:
        sys.exit(f"{args.address} not found (in range, and not connected to a phone?)")

    client = None
    for attempt in range(3):
        try:
            client = BleakClient(device, timeout=30)
            await client.connect()
            break
        except Exception as err:  # BlueZ often aborts the first attempt
            print(f"connect attempt {attempt + 1} failed: {err}")
            await asyncio.sleep(2)
    else:
        sys.exit("could not connect")

    try:
        session = client_mod.BPW1Session(client, datetime.now().astimezone().tzinfo)
        await session.start()
        print(f"protocol version {session.version}, battery {await session.battery()}%")
        if args.set_time:
            await session.set_clock(datetime.now().astimezone())
            print("clock set")
        if args.measure_bp:
            print("measuring: the cuff will inflate ...")
            reading = await session.measure_blood_pressure(90)
            print(f"result: {reading}")
        result = await session.sync()
    finally:
        await client.disconnect()

    for r in result.blood_pressure:
        how = "watch menu" if r.started_on_watch else "scheduled/remote"
        print(f"BP    {r.time:%Y-%m-%d %H:%M:%S}  {r.systolic}/{r.diastolic}  pulse {r.pulse}  ({how})")
    for r in result.heart_rate:
        print(f"HR    {r.time:%Y-%m-%d %H:%M:%S}  {r.value}")
    for r in result.spo2:
        print(f"SpO2  {r.time:%Y-%m-%d %H:%M:%S}  {r.value}%")
    for day, hours in sorted(result.hourly_steps.items()):
        print(f"steps {day}: {sum(hours)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("address", help="the watch's Bluetooth address")
    parser.add_argument("--set-time", action="store_true", help="set the watch clock")
    parser.add_argument("--measure-bp", action="store_true", help="start a cuff measurement")
    parser.add_argument("-v", action="store_true", help="log every byte")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    if args.v:
        logging.getLogger("bpw1lib").setLevel(logging.DEBUG)
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
