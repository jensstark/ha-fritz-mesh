"""Sensors of the FRITZ!Mesh integration."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    UnitOfDataRate,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType

from .api import AccessPoint, ClientLink, Uplink, selected_clients
from .const import BACKHAUL_LAN, BACKHAULS, BAND_2_4, BAND_5, BAND_6, BANDS
from .coordinator import FritzMeshConfigEntry, FritzMeshCoordinator
from .entity import AccessPointEntity, ClientEntity

# The coordinator does all requests.
PARALLEL_UPDATES = 0

BAND_LABELS = {BAND_2_4: "2.4 GHz", BAND_5: "5 GHz", BAND_6: "6 GHz"}


@dataclass(frozen=True, kw_only=True)
class ClientSensorDescription(SensorEntityDescription):
    """A sensor of a client."""

    value_fn: Callable[[ClientLink], StateType]


def _connected(fn: Callable[[ClientLink], StateType]) -> Callable[[ClientLink], StateType]:
    return lambda c: fn(c) if c.connected else None


CLIENT_SENSORS: tuple[ClientSensorDescription, ...] = (
    ClientSensorDescription(
        key="access_point",
        translation_key="client_access_point",
        value_fn=_connected(lambda c: c.ap_name),
    ),
    ClientSensorDescription(
        key="band",
        translation_key="client_band",
        device_class=SensorDeviceClass.ENUM,
        options=BANDS,
        value_fn=_connected(lambda c: c.band),
    ),
    ClientSensorDescription(
        key="signal",
        translation_key="client_signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_connected(lambda c: c.signal),
    ),
    ClientSensorDescription(
        key="data_rate",
        translation_key="client_data_rate",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=_connected(lambda c: c.rate_down),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FritzMeshConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add client sensors now and access point sensors as the mesh list reveals them."""
    coordinator = entry.runtime_data
    async_add_entities(
        ClientSensor(coordinator, mac, name, description)
        for mac, name in selected_clients(entry.options).items()
        for description in CLIENT_SENSORS
    )

    known: set[str] = set()

    @callback
    def _add_access_point_sensors() -> None:
        if coordinator.data is None:
            return
        new: list[SensorEntity] = []
        for ap in coordinator.data.access_points.values():
            for entity in _access_point_sensors(coordinator, ap):
                if entity.unique_id is not None and entity.unique_id not in known:
                    known.add(entity.unique_id)
                    new.append(entity)
        if new:
            async_add_entities(new)

    _add_access_point_sensors()
    entry.async_on_unload(coordinator.async_add_listener(_add_access_point_sensors))


def _access_point_sensors(coordinator: FritzMeshCoordinator, ap: AccessPoint) -> list[SensorEntity]:
    entities: list[SensorEntity] = [ClientCountSensor(coordinator, ap, band) for band in ap.bands]
    if ap.uplinks:
        entities.append(BackhaulSensor(coordinator, ap))
    for uplink in ap.uplinks:
        if uplink.kind == BACKHAUL_LAN:
            entities.append(UplinkRateSensor(coordinator, ap, uplink))
        else:
            entities.append(UplinkSignalSensor(coordinator, ap, uplink))
            entities.append(UplinkRateSensor(coordinator, ap, uplink))
    return entities


def radio_label(uplink: Uplink) -> str:
    """'5 GHz' or '5 GHz (2)' for the second radio of a band."""
    label = BAND_LABELS.get(uplink.band or "", "WLAN")
    suffix = uplink.key.removeprefix(uplink.band or "").lstrip("_")
    return f"{label} ({suffix})" if suffix else label


class ClientSensor(ClientEntity, SensorEntity):
    """Access point, band, signal or data rate of a client."""

    entity_description: ClientSensorDescription

    @property
    def native_value(self) -> StateType:
        """Value of the current link; None while the client is not connected."""
        client = self.client
        return None if client is None else self.entity_description.value_fn(client)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Details of the link on the access point sensor."""
        client = self.client
        if self.entity_description.key == "data_rate":
            return {"upload": client.rate_up if client and client.connected else None}
        if self.entity_description.key != "access_point":
            return None
        if client is None:
            return {"connected": False}
        last = (
            datetime.fromtimestamp(client.last_connected, UTC).isoformat()
            if client.last_connected
            else None
        )
        return {
            "connected": client.connected,
            "last_access_point": client.ap_name,
            "channel": client.channel,
            "channel_width": client.channel_width,
            "guest": client.guest,
            "snr": client.snr,
            "last_connected": last,
            "mac": self.mac,
        }


class ClientCountSensor(AccessPointEntity, SensorEntity):
    """Number of connected WLAN clients of one band."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: FritzMeshCoordinator, ap: AccessPoint, band: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            coordinator,
            ap,
            SensorEntityDescription(key=f"clients_{band}", translation_key=f"clients_{band}"),
        )
        self.band = band

    @property
    def native_value(self) -> int | None:
        """Number of clients."""
        ap = self.ap
        return None if ap is None else ap.clients.get(self.band, 0)


class BackhaulSensor(AccessPointEntity, SensorEntity):
    """How a repeater is connected: LAN or WLAN, and to which node."""

    def __init__(self, coordinator: FritzMeshCoordinator, ap: AccessPoint) -> None:
        """Initialize the sensor."""
        super().__init__(
            coordinator,
            ap,
            SensorEntityDescription(
                key="backhaul",
                translation_key="backhaul",
                device_class=SensorDeviceClass.ENUM,
                options=BACKHAULS,
            ),
        )

    @property
    def native_value(self) -> str | None:
        """LAN or WLAN."""
        ap = self.ap
        return None if ap is None else ap.backhaul

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """The node above and the number of links."""
        ap = self.ap
        if ap is None:
            return None
        return {
            "parent": ap.parent_name,
            "links": len([u for u in ap.uplinks if u.connected]),
        }


class _UplinkEntity(AccessPointEntity):
    """Base for the sensors of one backhaul link."""

    def __init__(
        self,
        coordinator: FritzMeshCoordinator,
        ap: AccessPoint,
        uplink: Uplink,
        description: SensorEntityDescription,
    ) -> None:
        """Initialize the entity."""
        super().__init__(
            coordinator, ap, description, unique_suffix=f"backhaul_{uplink.key}_{description.key}"
        )
        self.uplink_key = uplink.key
        self._attr_translation_placeholders = {"radio": radio_label(uplink)}

    @property
    def uplink(self) -> Uplink | None:
        """Current data of the link."""
        ap = self.ap
        if ap is None:
            return None
        return next((u for u in ap.uplinks if u.key == self.uplink_key), None)

    @property
    def available(self) -> bool:
        """Available while the link is listed."""
        return super().available and self.uplink is not None


class UplinkSignalSensor(_UplinkEntity, SensorEntity):
    """Signal of a WLAN backhaul link, as the node above receives the repeater."""

    def __init__(self, coordinator: FritzMeshCoordinator, ap: AccessPoint, uplink: Uplink) -> None:
        """Initialize the sensor."""
        super().__init__(
            coordinator,
            ap,
            uplink,
            SensorEntityDescription(
                key="signal",
                translation_key="backhaul_signal",
                device_class=SensorDeviceClass.SIGNAL_STRENGTH,
                native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
                state_class=SensorStateClass.MEASUREMENT,
            ),
        )

    @property
    def native_value(self) -> int | None:
        """Signal in dBm."""
        uplink = self.uplink
        return uplink.signal if uplink and uplink.connected else None

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Signal as the repeater receives the node above."""
        uplink = self.uplink
        return {
            "signal_repeater": uplink.signal_repeater if uplink and uplink.connected else None,
            "parent": uplink.parent_name if uplink else None,
        }


class UplinkRateSensor(_UplinkEntity, SensorEntity):
    """Data rate of a backhaul link towards the repeater."""

    def __init__(self, coordinator: FritzMeshCoordinator, ap: AccessPoint, uplink: Uplink) -> None:
        """Initialize the sensor."""
        lan = uplink.kind == BACKHAUL_LAN
        super().__init__(
            coordinator,
            ap,
            uplink,
            SensorEntityDescription(
                key="data_rate",
                translation_key="backhaul_lan_data_rate" if lan else "backhaul_data_rate",
                device_class=SensorDeviceClass.DATA_RATE,
                native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
                state_class=SensorStateClass.MEASUREMENT,
                suggested_display_precision=0,
            ),
        )

    @property
    def native_value(self) -> float | None:
        """Data rate from the node above to the repeater."""
        uplink = self.uplink
        return uplink.rate_down if uplink and uplink.connected else None

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Data rate in the other direction."""
        uplink = self.uplink
        return {
            "upload": uplink.rate_up if uplink and uplink.connected else None,
            "parent": uplink.parent_name if uplink else None,
        }
