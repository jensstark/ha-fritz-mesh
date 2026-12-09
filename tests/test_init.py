"""Tests of setup, background refresh, entities and unloading."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
import requests

from custom_components.fritz_mesh.const import DOMAIN

from .conftest import COOKIT, GONE, MASTER_MAC, WARP, FakeBox, setup_entry


def entity_id(hass: HomeAssistant, unique_id: str) -> str:
    """Entity ID of a sensor by unique ID."""
    found = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
    assert found is not None, unique_id
    return found


def ap_uid(mac: str, key: str) -> str:
    return f"{MASTER_MAC}_ap_{mac}_{key}"


def client_uid(mac: str, key: str) -> str:
    return f"{MASTER_MAC}_client_{mac}_{key}"


REPEATER_3 = "02:00:00:00:00:1B"
REPEATER_1 = "02:00:00:00:00:06"


async def test_entities(hass: HomeAssistant, init_entry: MockConfigEntry, box: FakeBox) -> None:
    assert init_entry.state is ConfigEntryState.LOADED
    assert box.fetches == 1

    state = hass.states.get(entity_id(hass, ap_uid(MASTER_MAC, "clients_2_4_ghz")))
    assert state is not None
    assert state.state == "18"
    assert state.attributes["friendly_name"] == "fritzbox WLAN clients 2.4 GHz"

    backhaul = hass.states.get(entity_id(hass, ap_uid(REPEATER_3, "backhaul")))
    assert backhaul is not None
    assert backhaul.state == "wlan"
    assert backhaul.attributes["parent"] == "repeater-2"
    assert backhaul.attributes["links"] == 3

    signal = hass.states.get(entity_id(hass, ap_uid(REPEATER_3, "backhaul_5_ghz_2_signal")))
    assert signal is not None
    assert signal.state == "-64"
    assert signal.attributes["signal_repeater"] == -62
    assert signal.attributes["friendly_name"] == "repeater-3 Backhaul 5 GHz (2) signal"

    rate = hass.states.get(entity_id(hass, ap_uid(REPEATER_3, "backhaul_2_4_ghz_data_rate")))
    assert rate is not None
    assert float(rate.state) == 43.0
    assert rate.attributes["upload"] == 1.0

    lan = hass.states.get(entity_id(hass, ap_uid(REPEATER_1, "backhaul_lan_data_rate")))
    assert lan is not None
    assert float(lan.state) == 1000.0
    assert lan.attributes["friendly_name"] == "repeater-1 Backhaul LAN data rate"

    # The FRITZ!Box has no backhaul sensor.
    assert (
        er.async_get(hass).async_get_entity_id("sensor", DOMAIN, ap_uid(MASTER_MAC, "backhaul"))
        is None
    )


async def test_client_entities(
    hass: HomeAssistant, init_entry: MockConfigEntry, box: FakeBox
) -> None:
    access_point = hass.states.get(entity_id(hass, client_uid(WARP, "access_point")))
    assert access_point is not None
    assert access_point.state == "repeater-1"
    assert access_point.entity_id == "sensor.wlan_clients_client_02_access_point"
    assert access_point.attributes["channel"] == 11
    assert access_point.attributes["connected"] is True
    assert access_point.attributes["last_connected"].startswith("2026-")

    band = hass.states.get(entity_id(hass, client_uid(WARP, "band")))
    assert band is not None
    assert band.state == "2_4_ghz"
    signal = hass.states.get(entity_id(hass, client_uid(WARP, "signal")))
    assert signal is not None
    assert signal.state == "-78"
    rate = hass.states.get(entity_id(hass, client_uid(WARP, "data_rate")))
    assert rate is not None
    assert float(rate.state) == 43.0
    assert rate.attributes["upload"] is None

    cookit = hass.states.get(entity_id(hass, client_uid(COOKIT, "band")))
    assert cookit is not None
    assert cookit.state == "5_ghz"

    # Selected but not in the mesh list: available, without values.
    gone = hass.states.get(entity_id(hass, client_uid(GONE, "access_point")))
    assert gone is not None
    assert gone.state == STATE_UNKNOWN
    assert gone.attributes["connected"] is False
    gone_rate = hass.states.get(entity_id(hass, client_uid(GONE, "data_rate")))
    assert gone_rate is not None
    assert gone_rate.attributes["upload"] is None


async def test_devices(hass: HomeAssistant, init_entry: MockConfigEntry) -> None:
    registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(registry, init_entry.entry_id)
    names = sorted(str(d.name) for d in devices)
    assert names == ["WLAN clients", "fritzbox", "repeater-1", "repeater-2", "repeater-3"]
    box_device = next(d for d in devices if d.name == "fritzbox")
    assert box_device.configuration_url == "http://fritz.example.lan"
    assert box_device.model == "FRITZ!Box 7590"
    assert (dr.CONNECTION_NETWORK_MAC, MASTER_MAC.lower()) in box_device.connections


async def test_disconnected_client(
    hass: HomeAssistant, init_entry: MockConfigEntry, box: FakeBox
) -> None:
    for node in box.meshlist["nodes"]:
        for interface in node["node_interfaces"]:
            for link in interface.get("node_links", []):
                link["state"] = "DISCONNECTED"
    await init_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_id(hass, client_uid(WARP, "access_point")))
    assert state is not None
    assert state.state == STATE_UNKNOWN
    assert state.attributes["connected"] is False
    assert state.attributes["last_access_point"] == "repeater-1"
    signal = hass.states.get(entity_id(hass, ap_uid(REPEATER_3, "backhaul_5_ghz_signal")))
    assert signal is not None
    assert signal.state == STATE_UNKNOWN
    assert signal.attributes["signal_repeater"] is None
    rate = hass.states.get(entity_id(hass, ap_uid(REPEATER_1, "backhaul_lan_data_rate")))
    assert rate is not None
    assert rate.state == STATE_UNKNOWN


async def test_waits_for_start(hass: HomeAssistant, entry: MockConfigEntry, box: FakeBox) -> None:
    hass.set_state(CoreState.starting)
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert box.connections == 0
    state = hass.states.get(entity_id(hass, client_uid(WARP, "signal")))
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert box.fetches == 1
    state = hass.states.get(entity_id(hass, client_uid(WARP, "signal")))
    assert state is not None
    assert state.state == "-78"


async def test_stopping_skips_refresh(
    hass: HomeAssistant, entry: MockConfigEntry, box: FakeBox
) -> None:
    hass.set_state(CoreState.starting)
    await setup_entry(hass, entry)
    hass.set_state(CoreState.stopping)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert box.connections == 0
    hass.set_state(CoreState.running)


async def test_polling_and_errors(
    hass: HomeAssistant,
    init_entry: MockConfigEntry,
    box: FakeBox,
    freezer: FrozenDateTimeFactory,
) -> None:
    sensor = entity_id(hass, ap_uid(MASTER_MAC, "clients_2_4_ghz"))
    box.get_error = requests.ConnectionError("down")
    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(sensor)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE

    box.get_error = None
    box.meshlist = {"nodes": []}
    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    state = hass.states.get(sensor)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE


async def test_access_point_leaves_and_returns(
    hass: HomeAssistant, init_entry: MockConfigEntry, box: FakeBox
) -> None:
    repeater = next(n for n in box.meshlist["nodes"] if n["device_name"] == "repeater-1")
    repeater["is_meshed"] = False
    await init_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_id(hass, ap_uid(REPEATER_1, "backhaul")))
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
    lan = hass.states.get(entity_id(hass, ap_uid(REPEATER_1, "backhaul_lan_data_rate")))
    assert lan is not None
    assert lan.state == STATE_UNAVAILABLE

    # When it comes back, its sensors return.
    repeater["is_meshed"] = True
    await init_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_id(hass, ap_uid(REPEATER_1, "backhaul")))
    assert state is not None
    assert state.state == "lan"


async def test_access_point_appears_later(
    hass: HomeAssistant, entry: MockConfigEntry, box: FakeBox
) -> None:
    repeater = next(n for n in box.meshlist["nodes"] if n["device_name"] == "repeater-1")
    repeater["is_meshed"] = False
    await setup_entry(hass, entry)
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("sensor", DOMAIN, ap_uid(REPEATER_1, "backhaul")) is None
    repeater["is_meshed"] = True
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_id(hass, ap_uid(REPEATER_1, "backhaul")))
    assert state is not None
    assert state.state == "lan"
    count = hass.states.get(entity_id(hass, ap_uid(REPEATER_1, "clients_2_4_ghz")))
    assert count is not None
    assert count.state == "5"


async def test_reauth_on_auth_error(
    hass: HomeAssistant, init_entry: MockConfigEntry, box: FakeBox
) -> None:
    box.password = "changed"
    await init_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert any(f["context"]["source"] == SOURCE_REAUTH for f in flows)


async def test_deselected_clients_are_removed(
    hass: HomeAssistant, entry: MockConfigEntry, box: FakeBox
) -> None:
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor", DOMAIN, client_uid("02:00:00:00:00:99", "signal"), config_entry=entry
    )
    ap_entity = registry.async_get_or_create(
        "sensor", DOMAIN, ap_uid(MASTER_MAC, "clients_5_ghz"), config_entry=entry
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert registry.async_get(old.entity_id) is None
    assert registry.async_get(ap_entity.entity_id) is not None
    assert registry.async_get(entity_id(hass, client_uid(WARP, "signal"))) is not None


async def test_options_change_reloads(
    hass: HomeAssistant, init_entry: MockConfigEntry, box: FakeBox
) -> None:
    hass.config_entries.async_update_entry(
        init_entry, options={"scan_interval_minutes": 10, "clients": {WARP: "client-02"}}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    registry = er.async_get(hass)
    assert registry.async_get_entity_id("sensor", DOMAIN, client_uid(COOKIT, "band")) is None
    assert init_entry.runtime_data.update_interval == timedelta(minutes=10)
    assert box.fetches == 2


async def test_unload(hass: HomeAssistant, init_entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(init_entry.entry_id)
    await hass.async_block_till_done()
    assert init_entry.state is ConfigEntryState.NOT_LOADED


@pytest.mark.parametrize("key", ["access_point", "band", "signal", "data_rate"])
async def test_client_sensor_keys(
    hass: HomeAssistant, init_entry: MockConfigEntry, key: str
) -> None:
    assert hass.states.get(entity_id(hass, client_uid(WARP, key))) is not None
