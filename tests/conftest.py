"""Fixtures for the FRITZ!Mesh tests: a fake TR-064 connection serving a recorded mesh list."""

from __future__ import annotations

from collections.abc import Generator
import copy
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.fritz_mesh.const import (
    CONF_CLIENTS,
    CONF_SCAN_INTERVAL_MINUTES,
    DOMAIN,
)

FIXTURES = Path(__file__).parent / "fixtures"
USER = "automation"
PASSWORD = "secret-password"
HOST = "fritz.example.lan"
MASTER_MAC = "02:00:00:00:00:01"
# Anonymized clients of the recorded mesh list.
WARP = "02:00:00:00:00:14"  # client-02, repeater-1, 2.4 GHz, -78 dBm
COOKIT = "02:00:00:00:00:4C"  # client-39, two disconnected links and one connected
WEAK = "02:00:00:00:00:1A"  # client-06, FRITZ!Box, -80 dBm, SNR 9
GONE = "02:00:00:00:FF:FF"  # selected but not in the mesh list
ENTRY_DATA: dict[str, Any] = {
    CONF_HOST: HOST,
    CONF_PORT: 49000,
    CONF_USERNAME: USER,
    CONF_PASSWORD: PASSWORD,
}
ENTRY_OPTIONS: dict[str, Any] = {
    CONF_SCAN_INTERVAL_MINUTES: 5,
    CONF_CLIENTS: {WARP: "client-02", COOKIT: "client-39", GONE: "gone"},
}


def load_meshlist() -> dict[str, Any]:
    """The anonymized mesh list of a FRITZ!Box 7590 with three repeaters."""
    data: dict[str, Any] = json.loads((FIXTURES / "meshlist.json").read_text(encoding="utf-8"))
    return data


class FakeBox:
    """State of the fake FRITZ!Box; tests change it to simulate cases."""

    def __init__(self) -> None:
        """Serve the recorded mesh list."""
        self.meshlist: Any = load_meshlist()
        self.password = PASSWORD
        self.connect_error: Exception | None = None
        self.action_error: Exception | None = None
        self.get_error: Exception | None = None
        self.status = 200
        self.connections = 0
        self.fetches = 0


class FakeResponse:
    """Minimal requests response."""

    def __init__(self, box: FakeBox) -> None:
        """Answer with the box state."""
        self.box = box

    def raise_for_status(self) -> None:
        """Raise like requests for HTTP errors."""
        if self.box.status >= 400:
            import requests

            raise requests.HTTPError(f"{self.box.status} error")

    def json(self) -> Any:
        """Return the mesh list (raise ValueError for invalid JSON)."""
        if isinstance(self.box.meshlist, ValueError):
            raise self.box.meshlist
        return copy.deepcopy(self.box.meshlist)


class FakeSession:
    """Minimal requests session."""

    def __init__(self, box: FakeBox) -> None:
        """Bind to the box."""
        self.box = box

    def get(self, url: str, timeout: float) -> FakeResponse:
        """Return the mesh list."""
        if self.box.get_error is not None:
            raise self.box.get_error
        assert url == f"http://{HOST}:49000/meshlist.lua?sid=0123"
        self.box.fetches += 1
        return FakeResponse(self.box)


class FakeFritzConnection:
    """Stands in for fritzconnection.FritzConnection."""

    box: FakeBox

    def __init__(self, **kwargs: Any) -> None:
        """Connect (the real class reads the TR-064 descriptions here)."""
        box = FakeFritzConnection.box
        if box.connect_error is not None:
            raise box.connect_error
        box.connections += 1
        self.address = f"http://{kwargs['address']}"
        self.port = kwargs["port"]
        self.password = kwargs["password"]
        self.session = FakeSession(box)

    def call_action(self, service: str, action: str) -> dict[str, str]:
        """Return the path of the mesh list."""
        from fritzconnection.core.exceptions import FritzAuthorizationError

        box = FakeFritzConnection.box
        if self.password != box.password:
            raise FritzAuthorizationError("401 Unauthorized")
        if box.action_error is not None:
            raise box.action_error
        assert (service, action) == ("Hosts1", "X_AVM-DE_GetMeshListPath")
        return {"NewX_AVM-DE_MeshListPath": "/meshlist.lua?sid=0123"}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations."""


@pytest.fixture
def box() -> Generator[FakeBox]:
    """The fake FRITZ!Box behind the patched FritzConnection."""
    fake = FakeBox()
    FakeFritzConnection.box = fake
    with patch("custom_components.fritz_mesh.api.FritzConnection", FakeFritzConnection):
        yield fake


@pytest.fixture
def entry() -> MockConfigEntry:
    """Config entry with three selected clients (one not in the mesh list)."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="fritzbox",
        unique_id=MASTER_MAC,
        data=dict(ENTRY_DATA),
        options=copy.deepcopy(ENTRY_OPTIONS),
    )


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the entry and wait for the background refresh."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
async def init_entry(hass: HomeAssistant, entry: MockConfigEntry, box: FakeBox) -> MockConfigEntry:
    """The entry is set up and has read the mesh list once."""
    await setup_entry(hass, entry)
    return entry
