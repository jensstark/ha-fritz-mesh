"""TR-064 access to the FRITZ!Box mesh list and its parser.

The mesh list (``Hosts1`` action ``X_AVM-DE_GetMeshListPath``) is a JSON document
with all nodes, their interfaces and the links between interfaces. Every link is
listed at both ends. For WLAN links, ``rx``/``tx`` values are given from the point of
view of ``node_1``; the parser turns them around if the access point is ``node_2``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
import logging
from typing import Any

from fritzconnection import FritzConnection
from fritzconnection.core.exceptions import (
    FritzAuthorizationError,
    FritzConnectionException,
    FritzSecurityError,
)
import requests

from .const import BACKHAUL_LAN, BACKHAUL_WLAN, BAND_2_4, BAND_5, BAND_6, REQUEST_TIMEOUT

_LOGGER = logging.getLogger(__name__)

SERVICE_HOSTS = "Hosts1"
ACTION_MESH_LIST_PATH = "X_AVM-DE_GetMeshListPath"
RESULT_MESH_LIST_PATH = "NewX_AVM-DE_MeshListPath"

UNKNOWN_SIGNAL = 255
STATE_CONNECTED = "CONNECTED"
ROLE_MASTER = "master"
ROLE_SLAVE = "slave"
OPMODE_REPEATER = "REPEATER"
OPMODE_STATION = "STATION"


class FritzMeshError(Exception):
    """Base error."""


class FritzMeshAuthError(FritzMeshError):
    """The FRITZ!Box refused the user name or password."""


class FritzMeshConnectionError(FritzMeshError):
    """The FRITZ!Box could not be reached or answered with an error."""


class FritzMeshDataError(FritzMeshError):
    """The mesh list is missing or cannot be read."""


@dataclass(frozen=True, slots=True)
class ClientLink:
    """The WLAN connection of one client (the best of its links)."""

    mac: str
    name: str
    connected: bool
    ap_mac: str
    ap_name: str
    band: str | None
    channel: int | None
    channel_width: str | None
    guest: bool
    signal: int | None
    snr: int | None
    rate_down: float | None
    rate_up: float | None
    last_connected: int | None


@dataclass(frozen=True, slots=True)
class Uplink:
    """One backhaul link of a repeater to the node above it."""

    key: str
    kind: str
    band: str | None
    parent_mac: str
    parent_name: str
    connected: bool
    signal: int | None
    signal_repeater: int | None
    rate_down: float | None
    rate_up: float | None


@dataclass(frozen=True, slots=True)
class LanPort:
    """One LAN link of an access point, as the mesh list reports it (for diagnostics)."""

    interface: str
    is_upstream: bool | None
    neighbor: str
    connected: bool


@dataclass(slots=True)
class AccessPoint:
    """The FRITZ!Box or a repeater of the mesh."""

    mac: str
    name: str
    model: str | None
    firmware: str | None
    role: str
    bands: list[str] = field(default_factory=list)
    clients: dict[str, int] = field(default_factory=dict)
    uplinks: list[Uplink] = field(default_factory=list)
    lan_ports: list[LanPort] = field(default_factory=list)

    @property
    def backhaul(self) -> str | None:
        """LAN or WLAN backhaul of a repeater (None for the FRITZ!Box)."""
        if self.role == ROLE_MASTER or not self.uplinks:
            return None
        connected = [u for u in self.uplinks if u.connected] or self.uplinks
        return BACKHAUL_LAN if any(u.kind == BACKHAUL_LAN for u in connected) else BACKHAUL_WLAN

    @property
    def parent_name(self) -> str | None:
        """Name of the node the repeater is connected to."""
        connected = [u for u in self.uplinks if u.connected] or self.uplinks
        return connected[0].parent_name if connected else None


@dataclass(slots=True)
class MeshData:
    """Parsed mesh list."""

    master_mac: str
    master_name: str
    access_points: dict[str, AccessPoint]
    clients: dict[str, ClientLink]
    wlan_clients: dict[str, str]
    node_count: int
    schema_version: str | None


def normalize_mac(value: str) -> str:
    """Upper-case MAC with colons."""
    return value.strip().upper().replace("-", ":")


def band_of(interface: Mapping[str, Any]) -> str | None:
    """Frequency band of a WLAN interface, from its frequency or else its name."""
    info = interface.get("current_channel_info") or {}
    freq = info.get("primary_freq")
    if isinstance(freq, int) and freq > 0:
        if freq < 3_000_000:
            return BAND_2_4
        if freq < 5_925_000:
            return BAND_5
        return BAND_6
    name = str(interface.get("name") or "")
    for marker, band in ((":2G:", BAND_2_4), (":5G:", BAND_5), (":6G:", BAND_6)):
        if marker in name:
            return band
    return None


def radio_key(interface: Mapping[str, Any], band: str | None) -> str:
    """Stable key of a repeater radio, e.g. '5_ghz' or '5_ghz_2' for UPLINK:5G:1."""
    name = str(interface.get("name") or "")
    index = name.rsplit(":", 1)[-1] if name.count(":") >= 2 else "0"
    base = band or "wlan"
    return base if index in ("", "0") else f"{base}_{int(index) + 1 if index.isdigit() else index}"


def _signal(value: object) -> int | None:
    if not isinstance(value, int) or value == UNKNOWN_SIGNAL or value > 0:
        return None
    return value


def _snr(value: object) -> int | None:
    if not isinstance(value, int) or value == UNKNOWN_SIGNAL or value < 0:
        return None
    return value


def _rate(value: object) -> float | None:
    """kbit/s to Mbit/s; 0 means 'not reported' (repeaters report no client upload)."""
    if not isinstance(value, int | float) or value <= 0:
        return None
    return round(float(value) / 1000, 1)


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and value >= 0 else None


def _node_name(node: Mapping[str, Any], mac: str) -> str:
    for key in ("device_name", "device_friendly_name", "device_name_lldp"):
        if value := node.get(key):
            return str(value)
    return mac


def _better(new: ClientLink, old: ClientLink) -> bool:
    """Prefer connected links, then the higher download rate, then the stronger signal."""
    if new.connected != old.connected:
        return new.connected
    if (new.rate_down or 0) != (old.rate_down or 0):
        return (new.rate_down or 0) > (old.rate_down or 0)
    return (new.signal or -999) > (old.signal or -999)


def parse_mesh(data: Mapping[str, Any]) -> MeshData:
    """Turn the mesh list into access points, backhaul links and client links."""
    nodes_list = data.get("nodes")
    if not isinstance(nodes_list, list) or not nodes_list:
        raise FritzMeshDataError("mesh list has no nodes")
    nodes: dict[str, Mapping[str, Any]] = {str(n.get("uid")): n for n in nodes_list}
    interfaces: dict[str, Mapping[str, Any]] = {
        str(i.get("uid")): i for n in nodes_list for i in n.get("node_interfaces") or []
    }

    def mac_of(node: Mapping[str, Any]) -> str:
        return normalize_mac(str(node.get("device_mac_address") or node.get("uid")))

    access_points: dict[str, AccessPoint] = {}
    master: AccessPoint | None = None
    for node in nodes_list:
        role = node.get("mesh_role")
        if not node.get("is_meshed") or role not in (ROLE_MASTER, ROLE_SLAVE):
            continue
        mac = mac_of(node)
        bands = sorted(
            {
                band
                for i in node.get("node_interfaces") or []
                if i.get("type") == "WLAN"
                and str(i.get("opmode") or "").startswith("AP")
                and "MLD" not in str(i.get("opmode"))
                and (band := band_of(i)) is not None
            },
            key=[BAND_2_4, BAND_5, BAND_6].index,
        )
        ap = AccessPoint(
            mac=mac,
            name=_node_name(node, mac),
            model=node.get("device_model") or None,
            firmware=node.get("device_firmware_version") or None,
            role=str(role),
            bands=bands,
            clients=dict.fromkeys(bands, 0),
        )
        access_points[mac] = ap
        if role == ROLE_MASTER:
            master = ap
    if master is None:
        raise FritzMeshDataError("mesh list has no mesh master")

    clients: dict[str, ClientLink] = {}
    wlan_clients: dict[str, str] = {}
    counted: dict[str, set[tuple[str, str]]] = {}
    seen: set[str] = set()
    lan_links: list[_RawLanLink] = []
    for node in nodes_list:
        for interface in node.get("node_interfaces") or []:
            for link in interface.get("node_links") or []:
                uid = str(link.get("uid"))
                if uid in seen:
                    continue
                seen.add(uid)
                node_1 = nodes.get(str(link.get("node_1_uid")))
                node_2 = nodes.get(str(link.get("node_2_uid")))
                if_1 = interfaces.get(str(link.get("node_interface_1_uid")), {})
                if_2 = interfaces.get(str(link.get("node_interface_2_uid")), {})
                if node_1 is None or node_2 is None:
                    continue
                connected = link.get("state") == STATE_CONNECTED
                if link.get("type") == "WLAN":
                    _wlan_link(
                        link,
                        side_1=(node_1, if_1),
                        side_2=(node_2, if_2),
                        connected=connected,
                        access_points=access_points,
                        clients=clients,
                        wlan_clients=wlan_clients,
                        counted=counted,
                        mac_of=mac_of,
                    )
                else:
                    lan_links.append((link, node_1, if_1, node_2, if_2, connected))
                    _lan_link(
                        link,
                        side_1=(node_1, if_1),
                        side_2=(node_2, if_2),
                        connected=connected,
                        access_points=access_points,
                        mac_of=mac_of,
                    )

    _lan_ports_and_indirect_uplinks(lan_links, access_points=access_points, mac_of=mac_of)

    for node in nodes_list:
        mac = mac_of(node)
        if mac in access_points or mac in wlan_clients:
            continue
        if any(i.get("type") == "WLAN" for i in node.get("node_interfaces") or []):
            wlan_clients[mac] = _node_name(node, mac)

    for ap in access_points.values():
        ap.uplinks.sort(key=lambda u: u.key)
    return MeshData(
        master_mac=master.mac,
        master_name=master.name,
        access_points=access_points,
        clients=clients,
        wlan_clients=dict(sorted(wlan_clients.items(), key=lambda kv: kv[1].lower())),
        node_count=len(nodes_list),
        schema_version=data.get("schema_version"),
    )


def _wlan_link(
    link: Mapping[str, Any],
    *,
    side_1: tuple[Mapping[str, Any], Mapping[str, Any]],
    side_2: tuple[Mapping[str, Any], Mapping[str, Any]],
    connected: bool,
    access_points: dict[str, AccessPoint],
    clients: dict[str, ClientLink],
    wlan_clients: dict[str, str],
    counted: dict[str, set[tuple[str, str]]],
    mac_of: Callable[[Mapping[str, Any]], str],
) -> None:
    """Record one WLAN link: a repeater uplink or a client connection."""
    opmode_1 = str(side_1[1].get("opmode") or "")
    opmode_2 = str(side_2[1].get("opmode") or "")
    if opmode_1.startswith("AP"):
        (ap_node, ap_if), (other, other_if), swap = side_1, side_2, False
    elif opmode_2.startswith("AP"):
        (ap_node, ap_if), (other, other_if), swap = side_2, side_1, True
    else:
        return
    ap_mac = mac_of(ap_node)
    other_mac = mac_of(other)
    ap = access_points.get(ap_mac)
    if ap is None:
        return
    rx, tx = ("rx", "tx") if not swap else ("tx", "rx")
    band = band_of(ap_if)
    signal = _signal(link.get(f"{rx}_rcpi"))
    if other_if.get("opmode") == OPMODE_REPEATER or other_if.get("is_upstream"):
        repeater = access_points.get(other_mac)
        if repeater is not None:
            repeater.uplinks.append(
                Uplink(
                    key=radio_key(other_if, band),
                    kind=BACKHAUL_WLAN,
                    band=band,
                    parent_mac=ap_mac,
                    parent_name=ap.name,
                    connected=connected,
                    signal=signal,
                    signal_repeater=_signal(link.get(f"{tx}_rcpi")),
                    rate_down=_rate(link.get(f"cur_data_rate_{tx}")),
                    rate_up=_rate(link.get(f"cur_data_rate_{rx}")),
                )
            )
        return
    if other_mac in access_points:
        return
    name = _node_name(other, other_mac)
    wlan_clients[other_mac] = name
    raw_last = link.get("last_connected")
    client = ClientLink(
        mac=other_mac,
        name=name,
        connected=connected,
        ap_mac=ap_mac,
        ap_name=ap.name,
        band=band,
        channel=_int(ap_if.get("current_channel")),
        channel_width=(ap_if.get("current_channel_info") or {}).get("channel_width"),
        guest="GUEST" in str(ap_if.get("opmode") or ""),
        signal=signal,
        snr=_snr(link.get(f"{rx}_rsni")),
        rate_down=_rate(link.get(f"cur_data_rate_{tx}")) if connected else None,
        rate_up=_rate(link.get(f"cur_data_rate_{rx}")) if connected else None,
        last_connected=raw_last if isinstance(raw_last, int) and raw_last > 0 else None,
    )
    old = clients.get(other_mac)
    if old is None or _better(client, old):
        clients[other_mac] = client
    if connected and band is not None:
        seen_by_ap = counted.setdefault(ap_mac, set())
        if (other_mac, band) not in seen_by_ap:
            seen_by_ap.add((other_mac, band))
            ap.clients[band] = ap.clients.get(band, 0) + 1


def _lan_link(
    link: Mapping[str, Any],
    *,
    side_1: tuple[Mapping[str, Any], Mapping[str, Any]],
    side_2: tuple[Mapping[str, Any], Mapping[str, Any]],
    connected: bool,
    access_points: dict[str, AccessPoint],
    mac_of: Callable[[Mapping[str, Any]], str],
) -> None:
    """Record a LAN backhaul between two mesh nodes (the repeater side is upstream)."""
    for (child, child_if), (parent, _parent_if), swap in (
        (side_1, side_2, False),
        (side_2, side_1, True),
    ):
        child_ap = access_points.get(mac_of(child))
        parent_ap = access_points.get(mac_of(parent))
        if child_ap is None or parent_ap is None or child_ap.role != ROLE_SLAVE:
            continue
        if not child_if.get("is_upstream"):
            continue
        rx, tx = ("rx", "tx") if not swap else ("tx", "rx")
        child_ap.uplinks.append(
            Uplink(
                key=BACKHAUL_LAN,
                kind=BACKHAUL_LAN,
                band=None,
                parent_mac=parent_ap.mac,
                parent_name=parent_ap.name,
                connected=connected,
                signal=None,
                signal_repeater=None,
                rate_down=_rate(link.get(f"cur_data_rate_{tx}")),
                rate_up=_rate(link.get(f"cur_data_rate_{rx}")),
            )
        )
        return


_Raw = Mapping[str, Any]
_RawLanLink = tuple[_Raw, _Raw, _Raw, _Raw, _Raw, bool]


def _is_port(interface: Mapping[str, Any]) -> bool:
    """Tell whether the interface is a real LAN port (not the internal LANBridge)."""
    name = str(interface.get("name") or "").upper()
    return interface.get("type") == "LAN" and "BRIDGE" not in name


def _lan_ports_and_indirect_uplinks(
    lan_links: list[_RawLanLink],
    *,
    access_points: dict[str, AccessPoint],
    mac_of: Callable[[Mapping[str, Any]], str],
) -> None:
    """Record LAN ports and find LAN backhauls that run through devices outside the mesh.

    A repeater plugged into an unmanaged or managed switch has its LAN link to the
    switch, not to a mesh node, and the FRITZ!Box may even list the switch below the
    repeater (the port is then not marked upstream). A repeater without a connected
    uplink is connected by LAN when one of its LAN ports leads, through devices
    outside the mesh, to a mesh node (that node is the parent), or when the port is
    marked upstream (the device at the other end is the parent). A port that leads
    nowhere and is not upstream is taken for a client plugged into the repeater.
    """
    neighbors: dict[str, list[tuple[Mapping[str, Any], Mapping[str, Any], bool]]] = {}
    for link, node_1, if_1, node_2, if_2, connected in lan_links:
        uid_1, uid_2 = str(node_1.get("uid")), str(node_2.get("uid"))
        neighbors.setdefault(uid_1, []).append((node_2, link, connected))
        neighbors.setdefault(uid_2, []).append((node_1, link, connected))
        for own, own_if, other in ((node_1, if_1, node_2), (node_2, if_2, node_1)):
            ap = access_points.get(mac_of(own))
            if ap is None or not _is_port(own_if):
                continue
            other_ap = access_points.get(mac_of(other))
            ap.lan_ports.append(
                LanPort(
                    interface=str(own_if.get("name") or ""),
                    is_upstream=own_if.get("is_upstream"),
                    neighbor=other_ap.role if other_ap else "other",
                    connected=connected,
                )
            )

    # (rank, uplink) per repeater; the best candidate wins
    candidates: dict[str, tuple[tuple[int, int], Uplink]] = {}
    for link, node_1, if_1, node_2, if_2, connected in lan_links:
        if not connected:
            continue
        sides = ((node_1, if_1, node_2, False), (node_2, if_2, node_1, True))
        for repeater, rep_if, other, swap in sides:
            ap = access_points.get(mac_of(repeater))
            if ap is None or ap.role != ROLE_SLAVE or not _is_port(rep_if):
                continue
            if access_points.get(mac_of(other)) is not None:
                continue  # direct link to a mesh node: handled by _lan_link
            if any(u.connected for u in ap.uplinks):
                continue
            parent = _mesh_node_behind(
                other,
                exclude=str(repeater.get("uid")),
                neighbors=neighbors,
                access_points=access_points,
                mac_of=mac_of,
            )
            if parent is None and not rep_if.get("is_upstream"):
                continue  # a client plugged into the repeater, not its way to the mesh
            parent_mac = parent.mac if parent else mac_of(other)
            parent_name = parent.name if parent else _node_name(other, parent_mac)
            rx, tx = ("rx", "tx") if not swap else ("tx", "rx")
            uplink = Uplink(
                key=BACKHAUL_LAN,
                kind=BACKHAUL_LAN,
                band=None,
                parent_mac=parent_mac,
                parent_name=parent_name,
                connected=True,
                signal=None,
                signal_repeater=None,
                rate_down=_rate(link.get(f"cur_data_rate_{tx}")),
                rate_up=_rate(link.get(f"cur_data_rate_{rx}")),
            )
            rank = (int(parent is not None), int(bool(rep_if.get("is_upstream"))))
            best = candidates.get(ap.mac)
            if best is None or rank > best[0]:
                candidates[ap.mac] = (rank, uplink)
    for mac, (_rank, uplink) in candidates.items():
        access_points[mac].uplinks.append(uplink)


def _mesh_node_behind(
    start: Mapping[str, Any],
    *,
    exclude: str,
    neighbors: Mapping[str, list[tuple[Mapping[str, Any], Mapping[str, Any], bool]]],
    access_points: Mapping[str, AccessPoint],
    mac_of: Callable[[Mapping[str, Any]], str],
) -> AccessPoint | None:
    """Find the nearest mesh node over connected LAN links, preferring the master."""
    queue = [start]
    visited = {exclude, str(start.get("uid"))}
    found: list[AccessPoint] = []
    while queue and not found:
        next_queue = []
        for node in queue:
            for other, _link, connected in neighbors.get(str(node.get("uid")), []):
                uid = str(other.get("uid"))
                if not connected or uid in visited:
                    continue
                visited.add(uid)
                ap = access_points.get(mac_of(other))
                if ap is not None:
                    found.append(ap)
                else:
                    next_queue.append(other)
        queue = next_queue
    if not found:
        return None
    return next((ap for ap in found if ap.role == ROLE_MASTER), found[0])


class FritzMeshApi:
    """Blocking TR-064 client; call its methods in the executor."""

    def __init__(self, host: str, port: int, username: str, password: str) -> None:
        """Store the connection settings; the connection is built on first use."""
        self.host = host
        self.port = port
        self._username = username
        self._password = password
        self._connection: FritzConnection | None = None

    def _connect(self) -> FritzConnection:
        if self._connection is None:
            self._connection = FritzConnection(
                address=self.host,
                port=self.port,
                user=self._username,
                password=self._password,
                timeout=REQUEST_TIMEOUT,
                use_cache=False,
            )
        return self._connection

    def fetch_raw(self) -> dict[str, Any]:
        """Return the mesh list as JSON."""
        try:
            connection = self._connect()
            result = connection.call_action(SERVICE_HOSTS, ACTION_MESH_LIST_PATH)
            path = str(result[RESULT_MESH_LIST_PATH])
            response = connection.session.get(
                f"{connection.address}:{connection.port}{path}", timeout=REQUEST_TIMEOUT
            )
            response.raise_for_status()
            data = response.json()
        except (FritzAuthorizationError, FritzSecurityError) as err:
            self._connection = None
            raise FritzMeshAuthError(str(err)) from err
        except (FritzConnectionException, requests.RequestException, OSError) as err:
            self._connection = None
            raise FritzMeshConnectionError(str(err) or type(err).__name__) from err
        except (KeyError, ValueError) as err:
            raise FritzMeshDataError(str(err) or type(err).__name__) from err
        if not isinstance(data, dict):
            raise FritzMeshDataError("mesh list is not a JSON object")
        return data

    def fetch(self) -> MeshData:
        """Return the parsed mesh list."""
        return parse_mesh(self.fetch_raw())


def selected_clients(options: Mapping[str, Any]) -> dict[str, str]:
    """Return the selected clients from the options as {MAC: name}."""
    value = options.get("clients") or {}
    if isinstance(value, Mapping):
        return {normalize_mac(str(k)): str(v) for k, v in value.items()}
    if isinstance(value, Iterable):
        return {normalize_mac(str(k)): normalize_mac(str(k)) for k in value}
    return {}
