"""Serve the bundled dashboard card and load it in the frontend."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Final

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.lovelace.const import CONF_RESOURCE_TYPE_WS, LOVELACE_DATA
from homeassistant.components.lovelace.resources import ResourceStorageCollection
from homeassistant.const import CONF_ID, CONF_TYPE, CONF_URL
from homeassistant.core import HomeAssistant

from .const import DOMAIN

CARD_URL: Final = f"/{DOMAIN}/syr-local-card.js"
CARD_PATH: Final = Path(__file__).parent / "frontend" / "syr-local-card.js"


def card_digest(path: Path = CARD_PATH) -> str:
    """Short content hash of the card file, used to bust browser caches."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


async def async_serve_card(hass: HomeAssistant) -> None:
    """Serve the card file. The path can only be registered once per start."""
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_PATH), cache_headers=True)]
    )


async def async_register_card(hass: HomeAssistant) -> None:
    """Add the card to the dashboard resources, or update the stored resource.

    The frontend replaces `window.customElements` while it starts. An extra page
    script races with that, and dashboards never find a card defined too early.
    Resources load after the start. Resources managed in YAML are read-only, so
    only then is the card loaded as a page script.

    The URL carries a hash of the file contents, so browsers fetch the card
    again whenever it changes, even if the version number stays the same.
    """
    digest = await hass.async_add_executor_job(card_digest)
    url = f"{CARD_URL}?v={digest}"
    resources = _stored_resources(hass)
    if resources is None:
        add_extra_js_url(hass, url)
        return

    data = {CONF_RESOURCE_TYPE_WS: "module", CONF_URL: url}
    items = await _async_card_items(resources)
    if not items:
        await resources.async_create_item(data)
        return
    first, *duplicates = items
    if first[CONF_URL] != url or first.get(CONF_TYPE) != "module":
        await resources.async_update_item(first[CONF_ID], data)
    for item in duplicates:
        await resources.async_delete_item(item[CONF_ID])


async def async_unregister_card(hass: HomeAssistant) -> None:
    """Remove the card from the dashboard resources."""
    if (resources := _stored_resources(hass)) is not None:
        for item in await _async_card_items(resources):
            await resources.async_delete_item(item[CONF_ID])


def _stored_resources(hass: HomeAssistant) -> ResourceStorageCollection | None:
    """Return the editable dashboard resources; None if they are managed in YAML."""
    lovelace = hass.data.get(LOVELACE_DATA)
    if lovelace is None or not isinstance(lovelace.resources, ResourceStorageCollection):
        return None
    return lovelace.resources


async def _async_card_items(resources: ResourceStorageCollection) -> list[dict[str, Any]]:
    """Return every stored resource that points at the card, whatever its version."""
    await resources.async_get_info()  # Loads the collection from storage.
    return [
        item
        for item in resources.async_items()
        if str(item.get(CONF_URL, "")).partition("?")[0] == CARD_URL
    ]
