"""Tests of the config, reauthentication and options flows."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import requests

from custom_components.fritz_mesh.const import CONF_CLIENTS, CONF_SCAN_INTERVAL_MINUTES, DOMAIN

from .conftest import COOKIT, ENTRY_DATA, GONE, HOST, MASTER_MAC, PASSWORD, USER, WARP, FakeBox

USER_INPUT: dict[str, Any] = {
    CONF_HOST: f" {HOST} ",
    CONF_PORT: 49000.0,
    CONF_USERNAME: USER,
    CONF_PASSWORD: PASSWORD,
}


async def test_user_flow(hass: HomeAssistant, box: FakeBox) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "clients"
    assert result["description_placeholders"] == {"access_points": "4", "clients": "45"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_CLIENTS: [WARP, COOKIT]}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "fritzbox"
    assert result["data"] == ENTRY_DATA
    assert result["options"] == {
        CONF_SCAN_INTERVAL_MINUTES: 5,
        CONF_CLIENTS: {WARP: "client-02", COOKIT: "client-39"},
    }
    assert result["result"].unique_id == MASTER_MAC
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"password": "other"}, "invalid_auth"),
        ({"connect_error": requests.ConnectionError("down")}, "cannot_connect"),
        ({"meshlist": {"nodes": []}}, "no_mesh"),
        ({"connect_error": RuntimeError("boom")}, "unknown"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant, box: FakeBox, change: dict[str, Any], error: str
) -> None:
    for key, value in change.items():
        setattr(box, key, value)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}


async def test_already_configured(hass: HomeAssistant, box: FakeBox) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=MASTER_MAC, data=dict(ENTRY_DATA)).add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], USER_INPUT)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(hass: HomeAssistant, init_entry: MockConfigEntry, box: FakeBox) -> None:
    box.password = "new-password"
    result = await init_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: USER, CONF_PASSWORD: "still-wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    with patch("custom_components.fritz_mesh.api.parse_mesh") as parse:
        parse.return_value.master_mac = "02:00:00:00:99:99"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_USERNAME: USER, CONF_PASSWORD: "new-password"}
        )
    assert result["errors"] == {"base": "wrong_device"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: USER, CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert init_entry.data[CONF_PASSWORD] == "new-password"
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_options_flow(hass: HomeAssistant, init_entry: MockConfigEntry, box: FakeBox) -> None:
    result = await hass.config_entries.options.async_init(init_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"] == {"clients": "45"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SCAN_INTERVAL_MINUTES: 10.0, CONF_CLIENTS: [WARP, GONE]},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert init_entry.options == {
        CONF_SCAN_INTERVAL_MINUTES: 10,
        CONF_CLIENTS: {WARP: "client-02", "02:00:00:00:FF:FF": "gone"},
    }
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_options_flow_without_data(
    hass: HomeAssistant, entry: MockConfigEntry, box: FakeBox
) -> None:
    entry.add_to_hass(hass)  # not set up: no mesh data
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["description_placeholders"] == {"clients": "0"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SCAN_INTERVAL_MINUTES: 5, CONF_CLIENTS: [GONE]},
    )
    assert entry.options[CONF_CLIENTS] == {GONE: "gone"}


async def test_user_step_suggests_no_host(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    schema = result["data_schema"]
    assert schema is not None
    # Without a default the host is required: a name like fritz.box may resolve
    # to a public address and hang the dialog.
    with pytest.raises(Exception, match="host"):
        schema({CONF_PORT: 49000, CONF_USERNAME: USER, CONF_PASSWORD: PASSWORD})
