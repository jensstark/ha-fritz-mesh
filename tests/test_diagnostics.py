"""Tests of the diagnostics."""

from __future__ import annotations

import json

from homeassistant.core import CoreState, HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fritz_mesh.diagnostics import async_get_config_entry_diagnostics

from .conftest import HOST, PASSWORD, FakeBox, setup_entry


async def test_diagnostics(hass: HomeAssistant, init_entry: MockConfigEntry) -> None:
    result = await async_get_config_entry_diagnostics(hass, init_entry)
    text = json.dumps(result)
    for secret in (PASSWORD, HOST, "02:00:00", "client-", "repeater-", "fritzbox"):
        assert secret not in text
    assert result["entry"]["options"]["clients"] == 3
    mesh = result["mesh"]
    assert mesh["nodes"] == 57
    assert mesh["clients_connected"] > 0
    roles = sorted(ap["role"] for ap in mesh["access_points"])
    assert roles == ["master", "slave", "slave", "slave"]
    wlan = next(ap for ap in mesh["access_points"] if ap["backhaul"] == "wlan")
    assert [u["parent"] for u in wlan["uplinks"]] == ["node_3", "node_3", "node_3"]
    lan = next(ap for ap in mesh["access_points"] if ap["backhaul"] == "lan")
    assert {
        "interface": "LAN:1",
        "is_upstream": True,
        "neighbor": "master",
        "connected": True,
    } in lan["lan_ports"]


async def test_diagnostics_before_first_refresh(
    hass: HomeAssistant, entry: MockConfigEntry, box: FakeBox
) -> None:
    hass.set_state(CoreState.starting)
    await setup_entry(hass, entry)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["has_data"] is False
    assert "mesh" not in result
    hass.set_state(CoreState.running)
