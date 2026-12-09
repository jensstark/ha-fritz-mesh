"""Config, reauthentication and options flows of the FRITZ!Mesh integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import probatio as vol

from .api import (
    FritzMeshApi,
    FritzMeshAuthError,
    FritzMeshConnectionError,
    FritzMeshDataError,
    MeshData,
    normalize_mac,
    selected_clients,
)
from .const import (
    CONF_CLIENTS,
    CONF_SCAN_INTERVAL_MINUTES,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MIN_SCAN_INTERVAL_MINUTES,
)
from .coordinator import FritzMeshConfigEntry, FritzMeshCoordinator

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
PORT_SELECTOR = NumberSelector(
    NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
)
INTERVAL_SELECTOR = NumberSelector(
    NumberSelectorConfig(
        min=MIN_SCAN_INTERVAL_MINUTES,
        max=MAX_SCAN_INTERVAL_MINUTES,
        step=1,
        unit_of_measurement="min",
        mode=NumberSelectorMode.BOX,
    )
)


def _user_schema(defaults: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            (
                vol.Required(CONF_HOST, default=defaults[CONF_HOST])
                if defaults.get(CONF_HOST)
                else vol.Required(CONF_HOST)
            ): str,
            vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): PORT_SELECTOR,
            vol.Required(vol.Secret(CONF_USERNAME), default=defaults.get(CONF_USERNAME, "")): str,
            vol.Required(vol.Secret(CONF_PASSWORD)): PASSWORD_SELECTOR,
        }
    )


def _clients_selector(known: Mapping[str, str], selected: Mapping[str, str]) -> SelectSelector:
    """Multiple choice of WLAN clients, labelled 'name (MAC)'; selected ones stay listed."""
    names = {**selected, **known}
    options = [
        SelectOptionDict(value=mac, label=f"{name} ({mac})")
        for mac, name in sorted(names.items(), key=lambda kv: (kv[1].lower(), kv[0]))
    ]
    return SelectSelector(
        SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.DROPDOWN)
    )


def _selection(
    chosen: list[str], known: Mapping[str, str], previous: Mapping[str, str]
) -> dict[str, str]:
    """Store {MAC: name} for the chosen clients."""
    result: dict[str, str] = {}
    for value in chosen:
        mac = normalize_mac(value)
        result[mac] = known.get(mac) or previous.get(mac) or mac
    return result


async def _fetch(hass: HomeAssistant, data: Mapping[str, Any]) -> tuple[MeshData | None, str]:
    """Read the mesh list; return (data, "") or (None, error key)."""
    api = FritzMeshApi(
        str(data[CONF_HOST]).strip(),
        int(data[CONF_PORT]),
        str(data[CONF_USERNAME]),
        str(data[CONF_PASSWORD]),
    )
    try:
        return await hass.async_add_executor_job(api.fetch), ""
    except FritzMeshAuthError:
        return None, "invalid_auth"
    except FritzMeshConnectionError:
        return None, "cannot_connect"
    except FritzMeshDataError:
        return None, "no_mesh"
    except Exception:
        _LOGGER.exception("Unexpected error while reading the mesh list")
        return None, "unknown"


class FritzMeshConfigFlow(ConfigFlow, domain=DOMAIN):
    """One config entry per FRITZ!Box (mesh master)."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._data: dict[str, Any] = {}
        self._mesh: MeshData | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: FritzMeshConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return FritzMeshOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for host, port, user name and password."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_HOST] = str(user_input[CONF_HOST]).strip()
            user_input[CONF_PORT] = int(user_input[CONF_PORT])
            mesh, error = await _fetch(self.hass, user_input)
            if mesh is None:
                errors["base"] = error
            else:
                await self.async_set_unique_id(mesh.master_mac)
                self._abort_if_unique_id_configured(updates={CONF_HOST: user_input[CONF_HOST]})
                self._data = user_input
                self._mesh = mesh
                return await self.async_step_clients()
        return self.async_show_form(
            step_id="user", data_schema=_user_schema(user_input or {}), errors=errors
        )

    async def async_step_clients(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the clients that get sensors."""
        if self._mesh is None:
            return await self.async_step_user()
        known = self._mesh.wlan_clients
        if user_input is not None:
            return self.async_create_entry(
                title=self._mesh.master_name,
                data=self._data,
                options={
                    CONF_SCAN_INTERVAL_MINUTES: DEFAULT_SCAN_INTERVAL_MINUTES,
                    CONF_CLIENTS: _selection(user_input.get(CONF_CLIENTS, []), known, {}),
                },
            )
        return self.async_show_form(
            step_id="clients",
            data_schema=vol.Schema(
                {vol.Optional(CONF_CLIENTS, default=[]): _clients_selector(known, {})}
            ),
            description_placeholders={
                "access_points": str(len(self._mesh.access_points)),
                "clients": str(len(known)),
            },
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauthentication after the FRITZ!Box refused the login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for user name and password again."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            mesh, error = await _fetch(self.hass, {**entry.data, **user_input})
            if mesh is None:
                errors["base"] = error
            elif mesh.master_mac != entry.unique_id:
                errors["base"] = "wrong_device"
            else:
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        vol.Secret(CONF_USERNAME), default=entry.data.get(CONF_USERNAME, "")
                    ): str,
                    vol.Required(vol.Secret(CONF_PASSWORD)): PASSWORD_SELECTOR,
                }
            ),
            description_placeholders={"host": str(entry.data.get(CONF_HOST))},
            errors=errors,
        )


class FritzMeshOptionsFlow(OptionsFlow):
    """Polling interval and selected clients."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        entry: FritzMeshConfigEntry = self.config_entry
        previous = selected_clients(entry.options)
        coordinator: FritzMeshCoordinator | None = getattr(entry, "runtime_data", None)
        known: Mapping[str, str] = {}
        if coordinator is not None and coordinator.data is not None:
            known = coordinator.data.wlan_clients
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SCAN_INTERVAL_MINUTES: int(user_input[CONF_SCAN_INTERVAL_MINUTES]),
                    CONF_CLIENTS: _selection(user_input.get(CONF_CLIENTS, []), known, previous),
                }
            )
        interval = entry.options.get(CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL_MINUTES, default=interval): INTERVAL_SELECTOR,
                    vol.Optional(CONF_CLIENTS, default=list(previous)): _clients_selector(
                        known, previous
                    ),
                }
            ),
            description_placeholders={"clients": str(len(known))},
        )
