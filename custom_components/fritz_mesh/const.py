"""Constants for the FRITZ!Mesh integration."""

from __future__ import annotations

from typing import Final

from homeassistant.const import Platform

DOMAIN: Final = "fritz_mesh"
PLATFORMS: Final = [Platform.SENSOR]

DEFAULT_PORT: Final = 49000
# Building the connection reads the TR-064 descriptions (about 5 s); the mesh list
# itself takes 7-8 s on a FRITZ!Box 7590 with 57 nodes.
# Seconds per connect/read; the mesh list arrives within ~8 s, so a box that
# does not answer fails the config flow quickly instead of hanging for a minute.
REQUEST_TIMEOUT: Final = 15

CONF_SCAN_INTERVAL_MINUTES: Final = "scan_interval_minutes"
DEFAULT_SCAN_INTERVAL_MINUTES: Final = 5
MIN_SCAN_INTERVAL_MINUTES: Final = 1
MAX_SCAN_INTERVAL_MINUTES: Final = 60

# Options: selected clients as {MAC: name at selection time}.
CONF_CLIENTS: Final = "clients"

BAND_2_4: Final = "2_4_ghz"
BAND_5: Final = "5_ghz"
BAND_6: Final = "6_ghz"
BANDS: Final = [BAND_2_4, BAND_5, BAND_6]

BACKHAUL_LAN: Final = "lan"
BACKHAUL_WLAN: Final = "wlan"
BACKHAULS: Final = [BACKHAUL_LAN, BACKHAUL_WLAN]

MANUFACTURER: Final = "AVM"
