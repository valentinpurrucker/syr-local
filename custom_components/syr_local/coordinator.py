"""Data update coordinator for SYR Local."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import UNDEFINED
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import CannotConnectError, SyrLocalClient
from .const import DEVICE_STALE_AFTER, DOMAIN, MAX_TRANSIENT_FAILURES, UPDATE_INTERVAL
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
        self._transient_failures = 0

    async def _async_update_data(self) -> SyrLocalState:
        try:
            state = await self.client.async_get_state()
        except SyrLocalError as err:
            if isinstance(err, CannotConnectError) and self._tolerate_failure():
                _LOGGER.debug("Keeping the last readings: %s", err)
                return self.data
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key=err.translation_key
            ) from err

        self._transient_failures = 0
        expected = self.config_entry.unique_id
        actual = state.device.serial
        if expected and actual and actual != expected:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="wrong_device"
            )
        if self._is_awaiting_first_read(state):
            state = replace(
                state,
                values=self.data.values,
                last_read=self.data.last_read,
                last_seen=state.last_seen or self.data.last_seen,
            )
        if actual:
            self._async_register_device(actual, state.device)
        return state

    def _tolerate_failure(self) -> bool:
        """Count a failed connection; True while the last readings may stay."""
        # After any other failure the old readings must stay hidden.
        if (
            not self.last_update_success
            or self.data is None
            or not self._is_fresh(self.data.last_seen)
        ):
            return False
        self._transient_failures += 1
        return self._transient_failures < MAX_TRANSIENT_FAILURES

    def _is_awaiting_first_read(self, state: SyrLocalState) -> bool:
        """True if the add-on restarted and our recent readings are still the latest."""
        return (
            self.last_update_success
            and self.data is not None
            and state.last_read is None
            and not state.values
            and bool(self.data.values)
            and self._is_fresh(self.data.last_read or self.data.last_seen)
        )

    @staticmethod
    def _is_fresh(moment: datetime | None) -> bool:
        return moment is not None and dt_util.utcnow() - moment <= DEVICE_STALE_AFTER

    @callback
    def _async_register_device(self, serial: str, device: DeviceInfo) -> None:
        """Create or update the registry device; entities only register it once, when added."""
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
        return (
            self.last_update_success
            and self.data is not None
            and self._is_fresh(self.data.last_seen)
        )
