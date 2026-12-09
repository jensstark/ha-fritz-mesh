"""Tests of the mesh list parser and the TR-064 client."""

from __future__ import annotations

import copy
from typing import Any

from fritzconnection.core.exceptions import FritzConnectionException, FritzSecurityError
import pytest
import requests

from custom_components.fritz_mesh.api import (
    FritzMeshApi,
    FritzMeshAuthError,
    FritzMeshConnectionError,
    FritzMeshDataError,
    band_of,
    normalize_mac,
    parse_mesh,
    radio_key,
    selected_clients,
)
from custom_components.fritz_mesh.const import BAND_2_4, BAND_5, BAND_6

from .conftest import COOKIT, HOST, MASTER_MAC, PASSWORD, USER, WARP, WEAK, FakeBox, load_meshlist


def test_access_points() -> None:
    data = parse_mesh(load_meshlist())
    assert data.master_mac == MASTER_MAC
    assert data.master_name == "fritzbox"
    assert data.node_count == 57
    assert data.schema_version == "9.5"
    names = {ap.name: ap for ap in data.access_points.values()}
    assert set(names) == {"fritzbox", "repeater-1", "repeater-2", "repeater-3"}
    box = names["fritzbox"]
    assert box.role == "master"
    assert box.model == "FRITZ!Box 7590"
    assert box.bands == [BAND_2_4, BAND_5]
    assert box.clients == {BAND_2_4: 18, BAND_5: 0}
    assert box.backhaul is None
    assert box.parent_name is None
    assert names["repeater-1"].clients == {BAND_2_4: 5, BAND_5: 1}


def test_lan_backhaul() -> None:
    data = parse_mesh(load_meshlist())
    rep = next(ap for ap in data.access_points.values() if ap.name == "repeater-1")
    assert rep.backhaul == "lan"
    assert rep.parent_name == "fritzbox"
    (uplink,) = rep.uplinks
    assert uplink.key == "lan"
    assert uplink.rate_down == 1000.0
    assert uplink.signal is None


def test_wlan_backhaul() -> None:
    data = parse_mesh(load_meshlist())
    rep = next(ap for ap in data.access_points.values() if ap.name == "repeater-3")
    assert rep.backhaul == "wlan"
    assert rep.parent_name == "repeater-2"
    assert [u.key for u in rep.uplinks] == ["2_4_ghz", "5_ghz", "5_ghz_2"]
    second = rep.uplinks[2]
    assert second.band == BAND_5
    assert (second.signal, second.signal_repeater) == (-64, -62)
    assert (second.rate_down, second.rate_up) == (1040.0, 975.0)


def test_clients() -> None:
    data = parse_mesh(load_meshlist())
    warp = data.clients[WARP]
    assert warp.connected
    assert warp.ap_name == "repeater-1"
    assert warp.band == BAND_2_4
    assert warp.channel == 11
    assert warp.signal == -78
    assert warp.snr is None  # repeaters report no SNR
    assert warp.rate_down == 43.0
    assert warp.rate_up is None  # repeaters report no client upload
    assert not warp.guest
    weak = data.clients[WEAK]
    assert (weak.ap_name, weak.signal, weak.snr) == ("fritzbox", -80, 9)
    assert weak.rate_up == 36.0
    # Best of three links: the connected one on the second 5 GHz radio.
    cookit = data.clients[COOKIT]
    assert cookit.connected
    assert cookit.channel == 116
    assert cookit.channel_width == "80 MHz"
    assert any(c.guest for c in data.clients.values())


def test_wlan_clients_without_link() -> None:
    data = parse_mesh(load_meshlist())
    assert len(data.wlan_clients) == 45
    without_link = set(data.wlan_clients) - set(data.clients)
    assert without_link
    assert MASTER_MAC not in data.wlan_clients
    assert list(data.wlan_clients.values()) == sorted(data.wlan_clients.values(), key=str.lower)


def _first_wlan_link(mesh: dict[str, Any]) -> dict[str, Any]:
    for node in mesh["nodes"]:
        for interface in node["node_interfaces"]:
            for link in interface.get("node_links", []):
                if link["type"] == "WLAN" and link["node_2_uid"] != link["node_1_uid"]:
                    return dict(link)
    raise AssertionError("no WLAN link")


def test_access_point_as_node_2() -> None:
    """rx/tx are given from node_1's view; the parser turns them for the AP side."""
    mesh = load_meshlist()
    link = _first_wlan_link(mesh)
    swapped = dict(link)
    for a, b in (("node_1_uid", "node_2_uid"), ("node_interface_1_uid", "node_interface_2_uid")):
        swapped[a], swapped[b] = link[b], link[a]
    for a, b in (
        ("cur_data_rate_rx", "cur_data_rate_tx"),
        ("rx_rcpi", "tx_rcpi"),
        ("rx_rsni", "tx_rsni"),
    ):
        swapped[a], swapped[b] = link[b], link[a]
    original = parse_mesh(mesh)
    for node in mesh["nodes"]:
        for interface in node["node_interfaces"]:
            interface["node_links"] = [
                swapped if lnk["uid"] == link["uid"] else lnk
                for lnk in interface.get("node_links", [])
            ]
    turned = parse_mesh(mesh)
    assert turned.clients == original.clients
    assert turned.access_points == original.access_points


def test_disconnected_only_and_unknown_values() -> None:
    mesh = load_meshlist()
    for node in mesh["nodes"]:
        for interface in node["node_interfaces"]:
            for link in interface.get("node_links", []):
                if link["type"] == "WLAN":
                    link["state"] = "DISCONNECTED"
                    link["rx_rcpi"] = 255
                    link["last_connected"] = 0
    data = parse_mesh(mesh)
    assert not any(c.connected for c in data.clients.values())
    assert all(c.rate_down is None and c.signal is None for c in data.clients.values())
    assert all(sum(ap.clients.values()) == 0 for ap in data.access_points.values())
    rep = next(ap for ap in data.access_points.values() if ap.name == "repeater-3")
    assert rep.backhaul == "wlan"  # only disconnected uplinks: still reported
    assert rep.parent_name == "repeater-2"


def test_invalid_mesh_lists() -> None:
    with pytest.raises(FritzMeshDataError):
        parse_mesh({"nodes": []})
    with pytest.raises(FritzMeshDataError):
        parse_mesh({})
    mesh = load_meshlist()
    for node in mesh["nodes"]:
        node["mesh_role"] = "unknown"
    with pytest.raises(FritzMeshDataError):
        parse_mesh(mesh)


def test_links_to_unknown_nodes_are_skipped() -> None:
    mesh = load_meshlist()
    link = _first_wlan_link(mesh)
    for node in mesh["nodes"]:
        for interface in node["node_interfaces"]:
            for lnk in interface.get("node_links", []):
                if lnk["uid"] == link["uid"]:
                    lnk["node_2_uid"] = "n-unknown"
    parse_mesh(mesh)
    # Neither side an access point interface: ignored.
    mesh = load_meshlist()
    for node in mesh["nodes"]:
        for interface in node["node_interfaces"]:
            if interface.get("opmode") in ("AP", "AP_GUEST"):
                interface["opmode"] = "OTHER"
    data = parse_mesh(mesh)
    assert data.clients == {}


def test_band_of() -> None:
    assert band_of({"current_channel_info": {"primary_freq": 2437000}}) == BAND_2_4
    assert band_of({"current_channel_info": {"primary_freq": 5260000}}) == BAND_5
    assert band_of({"current_channel_info": {"primary_freq": 5975000}}) == BAND_6
    assert band_of({"name": "AP:6G:0"}) == BAND_6
    assert band_of({"name": "AP:5G:1", "current_channel_info": None}) == BAND_5
    assert band_of({"name": "LAN:1"}) is None


def test_radio_key() -> None:
    assert radio_key({"name": "UPLINK:5G:0"}, BAND_5) == "5_ghz"
    assert radio_key({"name": "UPLINK:5G:1"}, BAND_5) == "5_ghz_2"
    assert radio_key({"name": "UPLINK"}, None) == "wlan"
    assert radio_key({"name": "UPLINK:5G:x"}, BAND_5) == "5_ghz_x"


def test_helpers() -> None:
    assert normalize_mac(" aa-bb-cc-dd-ee-ff ") == "AA:BB:CC:DD:EE:FF"
    assert selected_clients({"clients": {"aa:bb:cc:dd:ee:ff": "x"}}) == {"AA:BB:CC:DD:EE:FF": "x"}
    assert selected_clients({"clients": ["aa:bb:cc:dd:ee:ff"]}) == {
        "AA:BB:CC:DD:EE:FF": "AA:BB:CC:DD:EE:FF"
    }
    assert selected_clients({"clients": 5}) == {}
    assert selected_clients({}) == {}


def _api() -> FritzMeshApi:
    return FritzMeshApi(HOST, 49000, USER, PASSWORD)


def test_fetch(box: FakeBox) -> None:
    api = _api()
    assert api.fetch().master_mac == MASTER_MAC
    api.fetch()
    assert box.connections == 1  # connection is kept
    assert box.fetches == 2


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"password": "wrong"}, FritzMeshAuthError),
        ({"action_error": FritzSecurityError("606")}, FritzMeshAuthError),
        ({"connect_error": requests.ConnectionError("down")}, FritzMeshConnectionError),
        ({"connect_error": OSError()}, FritzMeshConnectionError),
        ({"action_error": FritzConnectionException("boom")}, FritzMeshConnectionError),
        ({"get_error": requests.Timeout("slow")}, FritzMeshConnectionError),
        ({"status": 500}, FritzMeshConnectionError),
        ({"meshlist": ValueError("no json")}, FritzMeshDataError),
        ({"meshlist": ["not", "a", "dict"]}, FritzMeshDataError),
    ],
)
def test_fetch_errors(box: FakeBox, change: dict[str, Any], error: type[Exception]) -> None:
    for key, value in change.items():
        setattr(box, key, copy.copy(value))
    with pytest.raises(error):
        _api().fetch_raw()


def test_reconnect_after_error(box: FakeBox) -> None:
    api = _api()
    box.get_error = requests.ConnectionError("down")
    with pytest.raises(FritzMeshConnectionError):
        api.fetch()
    box.get_error = None
    api.fetch()
    assert box.connections == 2


def test_missing_path(box: FakeBox, monkeypatch: pytest.MonkeyPatch) -> None:
    from custom_components.fritz_mesh import api as api_module

    monkeypatch.setattr(api_module, "RESULT_MESH_LIST_PATH", "Other")
    with pytest.raises(FritzMeshDataError):
        _api().fetch_raw()
