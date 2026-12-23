"""Data update coordinator for SYR Local."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import UNDEFINED
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import SyrLocalClient
from .const import DEVICE_STALE_AFTER, DOMAIN, UPDATE_INTERVAL
from .models import DeviceInfo, SyrLocalError, SyrLocalState

_LOGGER = logging.getLogger(__name__)

type SyrLocalConfigEntry = ConfigEntry[SyrLocalCoordinator]


class SyrLocalCoordinator(DataUpdateCoordinator[SyrLocalState]):
    """Poll the add-on's state API."""

    config_entry: SyrLocalConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SyrLocalConfigEntry, client: SyrLocalClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client

    async def _async_update_data(self) -> SyrLocalState:
        try:
            state = await self.client.async_get_state()
        except SyrLocalError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key=err.translation_key
            ) from err

        expected = self.config_entry.unique_id
        actual = state.device.serial
        if expected and actual and actual != expected:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="wrong_device"
            )
        if actual:
            self._async_register_device(actual, state.device)
        return state

    @callback
    def _async_register_device(self, serial: str, device: DeviceInfo) -> None:
        """Create or update the registry device; entities only register it once, when added."""
        # A restarted add-on knows only serial and model until the device polls again,
        # so a missing field must not erase the registered one.
        dr.async_get(self.hass).async_get_or_create(
            config_entry_id=self.config_entry.entry_id,
            identifiers={(DOMAIN, serial)},
            connections={(dr.CONNECTION_NETWORK_MAC, device.mac)} if device.mac else UNDEFINED,
            manufacturer=device.manufacturer or "SYR",
            model=device.model or UNDEFINED,
            name=f"SYR {device.model}" if device.model else "SYR water softener",
            serial_number=serial,
            sw_version=device.firmware or UNDEFINED,
        )

    @property
    def device_online(self) -> bool:
        """True if the device contacted the add-on within the last five minutes."""
        if not self.last_update_success or self.data is None:
            return False
        last_seen = self.data.last_seen
        return last_seen is not None and dt_util.utcnow() - last_seen <= DEVICE_STALE_AFTER
