"""The SYR Local integration (read-only)."""

from __future__ import annotations

from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import SyrLocalClient
from .const import DOMAIN
from .coordinator import SyrLocalConfigEntry, SyrLocalCoordinator
from .frontend import async_register_card, async_serve_card, async_unregister_card

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the dashboard card once per Home Assistant start."""
    await async_serve_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SyrLocalConfigEntry) -> bool:
    """Set up SYR Local from a config entry."""
    await async_register_card(hass)
    client = SyrLocalClient(
        async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_PORT]
    )
    coordinator = SyrLocalCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SyrLocalConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SyrLocalConfigEntry) -> None:
    """Remove the dashboard card together with the last config entry."""
    if not any(
        other.entry_id != entry.entry_id for other in hass.config_entries.async_entries(DOMAIN)
    ):
        await async_unregister_card(hass)
