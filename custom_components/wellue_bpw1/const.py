"""Constants for the Wellue BPW1 integration."""

from typing import Final

DOMAIN: Final = "wellue_bpw1"
MANUFACTURER: Final = "Wellue"
MODEL: Final = "BPW1"
DEVICE_LOCAL_NAME: Final = "BPW1"

CONF_POLL_INTERVAL: Final = "poll_interval"
DEFAULT_POLL_INTERVAL_MINUTES: Final = 15
MIN_POLL_INTERVAL_MINUTES: Final = 5
MAX_POLL_INTERVAL_MINUTES: Final = 240

# Seconds to wait for the watch to push a result after starting a measurement.
# The cuff cycle took about 34 seconds in testing.
MEASURE_TIMEOUT: Final = 90

# Readings stamped further than this into the future come from a wrong watch
# clock and would otherwise stay "latest" forever.
MAX_FUTURE_SKEW_SECONDS: Final = 600

STORAGE_VERSION: Final = 1

EVENT_BLOOD_PRESSURE: Final = f"{DOMAIN}_blood_pressure"
