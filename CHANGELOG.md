# Changelog

All notable changes to the Wellue BPW1 Home Assistant integration will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.2]

### Security

- Diagnostics no longer include reading values, the step count or the entry title, which carried part of the Bluetooth address. They keep the options, battery and when each reading was taken.

### Documentation

- The README lists every write the integration sends to the watch, when, and what was observed on a real BPW1.

## [1.0.1]

### Fixed

- Stop using the device-registry lookup by connection (`device_registry.async_get_device`), which Home Assistant 2026.11 deprecates and 2027.8 removes. Home Assistant logged a warning for every blood pressure event; the event's `device_id` is unchanged.

## [1.0.0]

### Added

- First version: Bluetooth discovery and setup of a Wellue BPW1 watch.
- Sensors for the latest blood pressure (systolic, diastolic, pulse, time), heart rate, blood oxygen, steps today, battery and last sync.
- **Measure blood pressure** button that starts a cuff measurement remotely and waits for the result.
- `wellue_bpw1_blood_pressure` event for every new reading.
- Sync interval option (default 15 minutes, only while the watch is in range).
- The watch's clock and time zone are set on every connection.
- Tested against Home Assistant 2026.11.1.
