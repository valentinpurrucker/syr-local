"""Config flow for SYR Local: manual setup, Supervisor discovery, reconfigure."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import probatio

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .api import SyrLocalClient
from .const import DEFAULT_HOST, DEFAULT_PORT, DOMAIN
from .models import NoDeviceError, SyrLocalError, SyrLocalState

_LOGGER = logging.getLogger(__name__)

CONNECTION_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_HOST, default=DEFAULT_HOST): TextSelector(),
        probatio.Required(CONF_PORT, default=DEFAULT_PORT): cv.port,
    }
)


@dataclass(frozen=True)
class _Discovery:
    data: dict[str, Any]
    serial: str
    title: str


class SyrLocalConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for SYR Local."""

    VERSION = 1

    _discovery: _Discovery | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _connection(user_input)
            try:
                state = await self._async_probe(data)
            except SyrLocalError as err:
                errors["base"] = err.translation_key
            else:
                await self.async_set_unique_id(state.device.serial)
                self._abort_if_unique_id_configured(updates=data)
                return self.async_create_entry(title=_title(state), data=data)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(CONNECTION_SCHEMA, user_input),
            errors=errors,
        )

    async def async_step_hassio(
        self, discovery_info: HassioServiceInfo
    ) -> ConfigFlowResult:
        """Handle discovery from the SYR Local add-on."""
        config = discovery_info.config
        host, port = config.get(CONF_HOST), config.get(CONF_PORT)
        if (
            not isinstance(host, str)
            or not host
            or isinstance(port, bool)
            or not isinstance(port, int)
            or not 0 < port < 65536
        ):
            return self.async_abort(reason="invalid_discovery_info")
        data = {CONF_HOST: host, CONF_PORT: port}
        try:
            state = await self._async_probe(data)
        except SyrLocalError as err:
            return self.async_abort(reason=err.translation_key)
        await self.async_set_unique_id(state.device.serial)
        self._abort_if_unique_id_configured(updates=data)

        self._discovery = _Discovery(data, state.device.serial, _title(state))
        self.context["title_placeholders"] = {"name": self._discovery.title}
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        discovery = self._discovery
        assert discovery is not None
        if user_input is not None:
            return self.async_create_entry(title=discovery.title, data=discovery.data)
        return self.async_show_form(
            step_id="hassio_confirm",
            description_placeholders={"name": discovery.title, "serial": discovery.serial},
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _connection(user_input)
            try:
                state = await self._async_probe(data)
            except SyrLocalError as err:
                errors["base"] = err.translation_key
            else:
                await self.async_set_unique_id(state.device.serial)
                self._abort_if_unique_id_mismatch(reason="wrong_device")
                return self.async_update_reload_and_abort(entry, data_updates=data)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA, user_input or entry.data
            ),
            errors=errors,
        )

    async def _async_probe(self, data: dict[str, Any]) -> SyrLocalState:
        """Fetch the state once; raise if the add-on has not identified a device."""
        client = SyrLocalClient(
            async_get_clientsession(self.hass), data[CONF_HOST], data[CONF_PORT]
        )
        state = await client.async_get_state()
        if not state.device.serial:
            raise NoDeviceError
        return state


def _connection(user_input: dict[str, Any]) -> dict[str, Any]:
    return {CONF_HOST: user_input[CONF_HOST].strip(), CONF_PORT: int(user_input[CONF_PORT])}


def _title(state: SyrLocalState) -> str:
    return f"SYR {state.device.model}" if state.device.model else "SYR Local"
