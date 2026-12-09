"""Base entities of the FRITZ!Mesh integration."""

from __future__ import annotations

from homeassistant.const import CONF_HOST
from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceEntryType,
    DeviceInfo,
)
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import AccessPoint, ClientLink
from .const import DOMAIN, MANUFACTURER
from .coordinator import FritzMeshConfigEntry, FritzMeshCoordinator


def ap_unique_id_prefix(entry: FritzMeshConfigEntry, mac: str) -> str:
    """Return the unique ID prefix of the entities of one access point."""
    return f"{entry.unique_id}_ap_{mac}_"


def client_unique_id_prefix(entry: FritzMeshConfigEntry, mac: str) -> str:
    """Return the unique ID prefix of one client's entities ('' for all clients)."""
    return f"{entry.unique_id}_client_{mac}_" if mac else f"{entry.unique_id}_client_"


def clients_device_info(entry: FritzMeshConfigEntry) -> DeviceInfo:
    """Return the collective device that holds the sensors of all selected clients."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.unique_id}_clients")},
        translation_key="clients",
        manufacturer=MANUFACTURER,
        model="FRITZ!Mesh",
        entry_type=DeviceEntryType.SERVICE,
    )


class AccessPointEntity(CoordinatorEntity[FritzMeshCoordinator]):
    """An entity of the FRITZ!Box or of a repeater (one device each)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: FritzMeshCoordinator,
        ap: AccessPoint,
        description: EntityDescription,
        unique_suffix: str | None = None,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self.mac = ap.mac
        entry = coordinator.config_entry
        self._attr_unique_id = ap_unique_id_prefix(entry, ap.mac) + (
            unique_suffix or description.key
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, ap.mac)},
            connections={(CONNECTION_NETWORK_MAC, ap.mac)},
            name=ap.name,
            manufacturer=MANUFACTURER,
            model=ap.model,
            sw_version=ap.firmware,
            configuration_url=(
                f"http://{entry.data[CONF_HOST]}" if ap.mac == entry.unique_id else None
            ),
        )

    @property
    def ap(self) -> AccessPoint | None:
        """Current data of the access point."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.access_points.get(self.mac)

    @property
    def available(self) -> bool:
        """Available while the access point is part of the mesh list."""
        return super().available and self.ap is not None


class ClientEntity(CoordinatorEntity[FritzMeshCoordinator]):
    """An entity of one selected client, on the collective client device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: FritzMeshCoordinator,
        mac: str,
        name: str,
        description: EntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self.mac = mac
        entry = coordinator.config_entry
        self._attr_unique_id = client_unique_id_prefix(entry, mac) + description.key
        self._attr_translation_placeholders = {"client": name}
        self._attr_device_info = clients_device_info(entry)

    @property
    def client(self) -> ClientLink | None:
        """Current WLAN link of the client, None if the mesh list does not know it."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.clients.get(self.mac)

    @property
    def available(self) -> bool:
        """Available once the mesh list has been read."""
        return super().available and self.coordinator.data is not None
