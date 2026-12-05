"""Constants for Heatmiser WiFi Time Sync."""

DOMAIN = "heatmiser_time_sync"
PLATFORMS = ["button", "sensor"]
CONF_ENABLE_CLIMATE = "enable_climate"
CONF_EXTRA_PROGRAM = "extra_program"

CONF_SYNC_INTERVAL = "sync_interval"
CONF_SYNC_ON_START = "sync_on_start"

DEFAULT_NAME = "Heatmiser"
DEFAULT_PORT = 8068
DEFAULT_PIN = "0000"
DEFAULT_SYNC_INTERVAL = 6
DEFAULT_SYNC_ON_START = True
DEFAULT_TIMEOUT = 5.0
