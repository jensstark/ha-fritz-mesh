"""FRITZ!Mesh: WLAN quality per device from the mesh list of a FRITZ!Box."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.start import async_at_started

from .api import FritzMeshApi, selected_clients
from .const import DEFAULT_PORT, PLATFORMS
from .coordinator import FritzMeshConfigEntry, FritzMeshCoordinator
from .entity import client_unique_id_prefix


async def async_setup_entry(hass: HomeAssistant, entry: FritzMeshConfigEntry) -> bool:
    """Set up the entry without contacting the FRITZ!Box.

    Building the TR-064 connection and reading the mesh list take more than ten
    seconds, and the FRITZ!Box is busy while Home Assistant starts. The first
    refresh therefore runs in the background after the start.
    """
    api = FritzMeshApi(
        entry.data[CONF_HOST],
        int(entry.data.get(CONF_PORT, DEFAULT_PORT)),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = FritzMeshCoordinator(hass, entry, api)
    entry.runtime_data = coordinator
    _remove_deselected_clients(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def _first_refresh(_hass: HomeAssistant) -> None:
        if hass.state is CoreState.stopping:
            return
        entry.async_create_background_task(
            hass, coordinator.async_refresh(), name=f"fritz_mesh first refresh {entry.title}"
        )

    entry.async_on_unload(async_at_started(hass, _first_refresh))
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


@callback
def _remove_deselected_clients(hass: HomeAssistant, entry: FritzMeshConfigEntry) -> None:
    """Remove the entities of clients that are no longer selected."""
    registry = er.async_get(hass)
    keep = {client_unique_id_prefix(entry, mac) for mac in selected_clients(entry.options)}
    marker = client_unique_id_prefix(entry, "")
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.unique_id.startswith(marker) and not any(
            entity.unique_id.startswith(prefix) for prefix in keep
        ):
            registry.async_remove(entity.entity_id)


async def _async_update_listener(hass: HomeAssistant, entry: FritzMeshConfigEntry) -> None:
    """Reload when the options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: FritzMeshConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
