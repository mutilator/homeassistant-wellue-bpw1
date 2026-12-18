# Wellue BPW1 integration for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/custom-components/hacs)

`wellue_bpw1` is a _custom component_ for [Home Assistant](https://www.home-assistant.io/). It reads blood pressure, pulse, heart rate, blood oxygen and steps from a **Wellue BPW1** blood pressure watch over Bluetooth, locally, with no cloud account. It can also start a measurement from Home Assistant.

## Requirements

- Home Assistant 2025.8 or newer (tested with 2026.11.1).
- A Bluetooth adapter that can make **connections** and is within range of the watch. Either works:
  - an adapter on the Home Assistant host, or
  - an [ESPHome Bluetooth proxy](https://esphome.io/components/bluetooth_proxy.html) with `active: true`.
- The watch can only talk to one thing at a time. While the MasWear phone app is connected to it, Home Assistant can't reach it.

## Installation

1. In HACS, add this repository as a custom repository (category: Integration), then install **Wellue BPW1**. To install manually instead, copy `custom_components/wellue_bpw1` into your `config/custom_components/` folder.
2. Restart Home Assistant.
3. The watch is discovered automatically: go to **Settings → Devices & services** and confirm it. You can also add it by hand with **Add integration → Wellue BPW1**.

## Entities

| Entity | Description |
|---|---|
| Systolic, Diastolic (mmHg) | Latest blood pressure reading |
| Pulse (bpm) | Pulse taken with that reading |
| Last measurement | When that reading was taken. Attribute `started_on_watch` is `true` if it was started from the watch's own menu. |
| Heart rate (bpm) | Latest standalone heart rate reading |
| Blood oxygen (%) | Latest SpO2 reading |
| Steps today | Today's step count |
| Battery, Last sync | Diagnostics |
| **Measure blood pressure** (button) | Starts a measurement. See the warning below. |

Readings keep their last value while the watch is out of range, and through Home Assistant restarts. Battery and steps become unavailable instead.

![Wellue BPW1 entities in Home Assistant](img/entities.png)

_The device page while the watch is out of range: battery and steps are unavailable, and the readings keep their last values._

> **Warning:** pressing **Measure blood pressure** inflates the cuff on the wearer's wrist. Only press it when the watch is worn correctly. The result arrives after about 35 seconds.

## How it works

- While the watch is advertising nearby, Home Assistant connects every 15 minutes, which you can change under **Configure**. Each time it:
  - sets the watch's clock,
  - downloads the stored history,
  - reads the battery,
  - and disconnects.
- Away from home the watch simply isn't polled.
- The watch keeps its history after a sync, so the phone app still sees everything.
- Reading times come from the watch's clock. The integration corrects the clock on every connection, but readings taken while the clock was wrong keep their wrong dates.

## What it writes to the watch

Reading the watch takes a feature request, a history request, a battery read, and acknowledgements of the data frames the watch sends, as the MasWear app does. Beyond that, the integration sends only these writes, each checked on a real BPW1:

| Write | When | Checked on | Observed effect |
|---|---|---|---|
| Set the time zone (command `09/00`) and the clock (`02/08`) | Every connection | BPW1, December 2026. The watch's firmware version can't be read over Bluetooth. | The clock, which read 9 February 2026, was correct afterwards. |
| Start a blood pressure measurement (`06/05`) | Only when you press **Measure blood pressure** | Same watch | The cuff inflated, and the watch sent the result about 34 seconds later. |

It never sends the watch's factory-reset, unbind or firmware-update commands.

## Security and privacy

The BPW1's Bluetooth link has **no pairing and no encryption**. This is a property of the watch, not of this integration. A capture of a full sync showed no pairing exchange, and the watch always uses the same fixed public address. In practice:

- Anyone within Bluetooth range can connect while the watch isn't connected to something else. They can read its stored blood pressure, heart rate, SpO2 and step history, start a cuff inflation, and change its clock. No app, account or confirmation on the watch is needed. This integration does exactly that.
- Readings travel in plain text, so a nearby radio sniffer can record them during any sync, including syncs with the phone app.
- The fixed address lets anyone who has seen the watch once recognize it again, and so track when its wearer is nearby.

There is nothing this integration can do to fix this. Keep it in mind when you wear the watch in public. When reporting issues, don't post your watch's address or unredacted debug logs, because the logs contain your readings. Diagnostics downloads leave out your readings and the watch's address and name.

## Automations

Every new reading fires a `wellue_bpw1_blood_pressure` event. Its data includes `systolic`, `diastolic`, `pulse`, `measured_at`, `started_on_watch` and `device_id`. The readings already stored on the watch when you first set it up do not fire events.

```yaml
triggers:
  - trigger: event
    event_type: wellue_bpw1_blood_pressure
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.systolic >= 140 }}"
actions:
  - action: notify.notify
    data:
      message: >
        High blood pressure: {{ trigger.event.data.systolic }}/{{ trigger.event.data.diastolic }}
```

## Troubleshooting

- **Watch not discovered:** close the MasWear app or turn off the phone's Bluetooth, and check that an adapter or proxy that supports connections is near the watch.
- **"Could not measure blood pressure":** the connection failed. Bluetooth links to the watch are weak at range, so try again closer to the adapter or proxy.
- To share logs when reporting an issue, enable debug logging for `custom_components.wellue_bpw1`. The log then shows every byte sent and received.

## Disclaimer

This is not a medical device integration. It is not affiliated with Wellue or with MasWear. Don't use it for diagnosis or treatment decisions.
