"""Diagnostics of the FRITZ!Mesh integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import CONF_CLIENTS
from .coordinator import FritzMeshConfigEntry

TO_REDACT = {CONF_PASSWORD, CONF_USERNAME, CONF_HOST, "unique_id", "title"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: FritzMeshConfigEntry
) -> dict[str, Any]:
    """Return the mesh structure without names, MAC or IP addresses."""
    coordinator = entry.runtime_data
    options = dict(entry.options)
    options[CONF_CLIENTS] = len(options.get(CONF_CLIENTS) or {})
    result: dict[str, Any] = {
        "entry": async_redact_data(
            {"data": dict(entry.data), "options": options, "unique_id": entry.unique_id},
            TO_REDACT,
        ),
        "last_update_success": coordinator.last_update_success,
        "has_data": coordinator.data is not None,
    }
    data = coordinator.data
    if data is None:
        return result
    names = {mac: f"node_{index}" for index, mac in enumerate(data.access_points, 1)}
    result["mesh"] = {
        "schema_version": data.schema_version,
        "nodes": data.node_count,
        "wlan_clients_known": len(data.wlan_clients),
        "clients_with_link": len(data.clients),
        "clients_connected": len([c for c in data.clients.values() if c.connected]),
        "access_points": [
            {
                "id": names[ap.mac],
                "role": ap.role,
                "model": ap.model,
                "firmware": ap.firmware,
                "bands": ap.bands,
                "clients": ap.clients,
                "backhaul": ap.backhaul,
                "uplinks": [
                    {
                        "key": u.key,
                        "kind": u.kind,
                        "band": u.band,
                        "parent": names.get(u.parent_mac, "other"),
                        "connected": u.connected,
                        "signal": u.signal,
                        "signal_repeater": u.signal_repeater,
                        "rate_down": u.rate_down,
                        "rate_up": u.rate_up,
                    }
                    for u in ap.uplinks
                ],
                "lan_ports": [
                    {
                        "interface": p.interface,
                        "is_upstream": p.is_upstream,
                        "neighbor": p.neighbor,
                        "connected": p.connected,
                    }
                    for p in ap.lan_ports
                ],
            }
            for ap in data.access_points.values()
        ],
    }
    return result
