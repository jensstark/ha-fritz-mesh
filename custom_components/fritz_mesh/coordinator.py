"""Coordinator of the FRITZ!Mesh integration."""

from __future__ import annotations

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    FritzMeshApi,
    FritzMeshAuthError,
    FritzMeshConnectionError,
    FritzMeshDataError,
    MeshData,
)
from .const import CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES, DOMAIN

_LOGGER = logging.getLogger(__name__)

type FritzMeshConfigEntry = ConfigEntry[FritzMeshCoordinator]


class FritzMeshCoordinator(DataUpdateCoordinator[MeshData | None]):
    """Reads the mesh list of one FRITZ!Box.

    The first refresh is started in the background once Home Assistant has
    started, so ``data`` is ``None`` until then.
    """

    config_entry: FritzMeshConfigEntry

    def __init__(self, hass: HomeAssistant, entry: FritzMeshConfigEntry, api: FritzMeshApi) -> None:
        """Initialize the coordinator."""
        minutes = int(entry.options.get(CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {api.host}",
            update_interval=timedelta(minutes=minutes),
        )
        self.api = api

    async def _async_update_data(self) -> MeshData:
        """Fetch and parse the mesh list (blocking, about 8 s)."""
        try:
            return await self.hass.async_add_executor_job(self.api.fetch)
        except FritzMeshAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except FritzMeshConnectionError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        except FritzMeshDataError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="invalid_data",
                translation_placeholders={"error": str(err)},
            ) from err
