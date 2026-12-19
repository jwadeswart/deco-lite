"""Constants for deco_lite."""

DOMAIN = "deco_lite"
CONF_SCAN_INTERVAL = "scan_interval"
DEFAULT_SCAN_INTERVAL = 60  # seconds
MIN_SCAN_INTERVAL = 30
WIFI_REFRESH_SECONDS = 300  # Wi-Fi on/off barely changes; read it every 5 minutes
EVENT = f"{DOMAIN}_event"

WIFI_NETWORKS = {
    # key: (label, path in the wlan config)
    "main": ("Main WiFi", ("band*", "host")),
    "guest": ("Guest WiFi", ("band*", "guest")),
    "iot": ("IoT WiFi", ("iot", "host")),
}
BANDS = {"band2_4": "2.4 GHz", "band5": "5 GHz", "band5_1": "5 GHz", "band5_2": "5 GHz (2)", "band6": "6 GHz", "wired": "Wired"}
CONF_WEAK_SIGNAL = "weak_signal"
DEFAULT_WEAK_SIGNAL = 1  # a satellite's backhaul at or below this level counts as weak
