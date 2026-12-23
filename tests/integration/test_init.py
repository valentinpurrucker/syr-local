from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.syr_local.api import CannotConnectError
from custom_components.syr_local.const import DOMAIN
from custom_components.syr_local.diagnostics import async_get_config_entry_diagnostics
from custom_components.syr_local.frontend import CARD_URL, card_digest
from custom_components.syr_local.models import InvalidStateError, UnsupportedVersionError, parse_state
from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL
from homeassistant.components.lovelace.const import LOVELACE_DATA
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from .conftest import SERIAL, make_payload, make_state


def entity_id(hass: HomeAssistant, platform: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{SERIAL}_{key}")
    assert found, key
    return found


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def poll(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def restarted_addon_payload(**meta: Any) -> dict[str, Any]:
    """The add-on right after a restart: identity from disk, no readings yet."""
    payload = make_payload(**{"last_seen": None, "last_read": None, "request_count": 0, **meta})
    payload["device"].update(firmware=None, mac=None, ip=None)
    payload["values"] = {}
    return payload


async def test_setup_creates_read_only_entities(
    hass: HomeAssistant, mock_get_state: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    expected = {
        "salt_weeks": ("5", "w"),
        "salt_kg": ("8.0", "kg"),
        "flow_lph": ("0.0", "L/h"),
        "remaining_capacity_l": ("1215", "L"),
        "total_water_l": ("583939", "L"),
        "resin_percent": ("60", "%"),
        "last_regeneration": ("2026-01-02T03:45:17+00:00", None),
    }
    for key, (value, unit) in expected.items():
        state = hass.states.get(entity_id(hass, "sensor", key))
        assert state is not None, key
        assert state.state == value, key
        assert state.attributes.get("unit_of_measurement") == unit, key

    assert hass.states.get(entity_id(hass, "binary_sensor", "regeneration_running")).state == STATE_OFF

    registry = er.async_get(hass)
    for key in ("pressure_bar", "regeneration_count"):
        assert registry.async_get(entity_id(hass, "sensor", key)).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    for key in ("status", "alarm"):
        assert registry.async_get(entity_id(hass, "sensor", key)).entity_category == "diagnostic"

    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, SERIAL), config_entry.entry_id)
    assert device is not None
    assert device.manufacturer == "SYR"
    assert device.model == "LEXplus10S"
    assert device.serial_number == SERIAL
    assert device.sw_version == "SLPS 2.0"
    assert (dr.CONNECTION_NETWORK_MAC, "0c:73:eb:50:ce:c9") in device.connections
    assert device.name == "SYR LEXplus10S"

    # Read-only by construction: no services, only sensor platforms.
    assert not hass.services.async_services_for_domain(DOMAIN)
    platforms = {entry.domain for entry in er.async_entries_for_config_entry(registry, config_entry.entry_id)}
    assert platforms == {"sensor", "binary_sensor"}

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_setup_retry_when_addon_unreachable(
    hass: HomeAssistant, mock_get_state: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_get_state.side_effect = CannotConnectError("x")
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_device_registry_follows_late_metadata(
    hass: HomeAssistant,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    complete = mock_get_state.return_value
    payload = make_payload()
    payload["device"].update(mac=None, firmware=None)
    seeded = parse_state(payload)

    def device() -> dr.DeviceEntry:
        found = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, SERIAL), config_entry.entry_id
        )
        assert found is not None
        return found

    mock_get_state.return_value = seeded
    await setup(hass, config_entry)
    device_id = device().id
    assert device().sw_version is None
    assert device().connections == set()

    mock_get_state.return_value = complete
    await poll(hass, freezer)
    assert device().id == device_id
    assert device().sw_version == "SLPS 2.0"
    assert device().connections == {(dr.CONNECTION_NETWORK_MAC, "0c:73:eb:50:ce:c9")}

    mock_get_state.return_value = seeded
    await poll(hass, freezer)
    assert device().sw_version == "SLPS 2.0"
    assert device().connections == {(dr.CONNECTION_NETWORK_MAC, "0c:73:eb:50:ce:c9")}


async def test_unavailable_when_device_stale(
    hass: HomeAssistant, mock_get_state: AsyncMock, config_entry: MockConfigEntry
) -> None:
    stale = (dt_util.utcnow() - timedelta(minutes=6)).isoformat()
    mock_get_state.return_value = make_state(last_seen=stale)
    await setup(hass, config_entry)
    assert hass.states.get(entity_id(hass, "sensor", "salt_weeks")).state == STATE_UNAVAILABLE


async def test_short_addon_outage_keeps_the_last_readings(
    hass: HomeAssistant,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    sensor = entity_id(hass, "sensor", "salt_weeks")

    for _ in range(2):
        mock_get_state.side_effect = CannotConnectError("x")
        for _ in range(2):
            await poll(hass, freezer)
            assert hass.states.get(sensor).state == "5"

        # A successful poll starts the count again.
        mock_get_state.side_effect = None
        mock_get_state.return_value = make_state()
        await poll(hass, freezer)
        assert hass.states.get(sensor).state == "5"


async def test_unavailable_when_addon_stays_unreachable(
    hass: HomeAssistant,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    sensor = entity_id(hass, "sensor", "salt_weeks")

    mock_get_state.side_effect = CannotConnectError("x")
    states = []
    for _ in range(4):
        await poll(hass, freezer)
        states.append(hass.states.get(sensor).state)
    assert states == ["5", "5", STATE_UNAVAILABLE, STATE_UNAVAILABLE]

    mock_get_state.side_effect = None
    mock_get_state.return_value = make_state()
    await poll(hass, freezer)
    assert hass.states.get(sensor).state == "5"


async def test_outage_is_not_tolerated_once_the_device_is_stale(
    hass: HomeAssistant,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    almost_stale = (dt_util.utcnow() - timedelta(minutes=4, seconds=45)).isoformat()
    mock_get_state.return_value = make_state(last_seen=almost_stale)
    await setup(hass, config_entry)
    sensor = entity_id(hass, "sensor", "salt_weeks")
    assert hass.states.get(sensor).state == "5"

    mock_get_state.side_effect = CannotConnectError("x")
    await poll(hass, freezer)
    assert hass.states.get(sensor).state == STATE_UNAVAILABLE
    assert config_entry.runtime_data.last_update_success is False


@pytest.mark.parametrize("error", [InvalidStateError("x"), UnsupportedVersionError("x")])
async def test_invalid_answers_are_not_tolerated(
    hass: HomeAssistant,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
    error: Exception,
) -> None:
    await setup(hass, config_entry)
    sensor = entity_id(hass, "sensor", "salt_weeks")

    mock_get_state.side_effect = error
    await poll(hass, freezer)
    assert hass.states.get(sensor).state == STATE_UNAVAILABLE

    # Losing the connection as well must not bring the old readings back.
    mock_get_state.side_effect = CannotConnectError("x")
    await poll(hass, freezer)
    assert hass.states.get(sensor).state == STATE_UNAVAILABLE


async def test_addon_restart_keeps_readings_until_the_device_answers(
    hass: HomeAssistant,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    sensor = entity_id(hass, "sensor", "salt_weeks")
    running = entity_id(hass, "binary_sensor", "regeneration_running")

    mock_get_state.return_value = parse_state(restarted_addon_payload())
    await poll(hass, freezer)
    assert hass.states.get(sensor).state == "5"
    assert hass.states.get(running).state == STATE_OFF

    # The softener is back but has only sent its identity so far.
    now = dt_util.utcnow().isoformat()
    mock_get_state.return_value = parse_state(restarted_addon_payload(last_seen=now))
    await poll(hass, freezer)
    assert hass.states.get(sensor).state == "5"

    payload = make_payload()
    payload["values"]["salt_weeks"] = 4
    mock_get_state.return_value = parse_state(payload)
    await poll(hass, freezer)
    assert hass.states.get(sensor).state == "4"


async def test_addon_restart_with_a_silent_device_ends_unavailable(
    hass: HomeAssistant,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    sensor = entity_id(hass, "sensor", "salt_weeks")

    mock_get_state.return_value = parse_state(restarted_addon_payload())
    states = []
    for _ in range(11):
        await poll(hass, freezer)
        states.append(hass.states.get(sensor).state)
    # 9 polls x 31 s are within five minutes, the 10th is not.
    assert states == ["5"] * 9 + [STATE_UNAVAILABLE] * 2


async def test_old_readings_are_not_kept_for_a_device_that_sends_none(
    hass: HomeAssistant,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    sensor = entity_id(hass, "sensor", "salt_weeks")

    states = []
    for _ in range(10):
        now = (dt_util.utcnow() + timedelta(seconds=31)).isoformat()
        mock_get_state.return_value = parse_state(restarted_addon_payload(last_seen=now))
        await poll(hass, freezer)
        states.append(hass.states.get(sensor).state)
    assert states == ["5"] * 9 + [STATE_UNKNOWN]


async def test_unavailable_when_addon_reports_another_device(
    hass: HomeAssistant,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    await setup(hass, config_entry)
    sensor = entity_id(hass, "sensor", "salt_weeks")
    assert hass.states.get(sensor).state == "5"

    payload = make_payload()
    payload["device"]["serial"] = "999999999"
    mock_get_state.return_value = parse_state(payload)
    await poll(hass, freezer)
    assert hass.states.get(sensor).state == STATE_UNAVAILABLE


async def test_diagnostics_are_redacted(
    hass: HomeAssistant, mock_get_state: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup(hass, config_entry)
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    assert diagnostics["addon_url"] == "http://local-syr-local:8099/api/v1/state"
    assert diagnostics["coordinator"]["last_update_success"] is True
    assert diagnostics["coordinator"]["device_online"] is True
    device = diagnostics["state"]["device"]
    assert device["serial"] == device["mac"] == device["ip"] == "**REDACTED**"
    assert diagnostics["entry"]["unique_id"] == "**REDACTED**"
    assert diagnostics["state"]["values"]["total_water_l"] == 583939
    assert SERIAL not in str(diagnostics)
    assert "0c:73:eb:50:ce:c9" not in str(diagnostics)


async def test_diagnostics_when_not_loaded(
    hass: HomeAssistant, mock_get_state: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_get_state.side_effect = CannotConnectError("x")
    await setup(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert await async_get_config_entry_diagnostics(hass, config_entry) == {
        "entry": {
            "title": "**REDACTED**",
            "unique_id": "**REDACTED**",
            "data": {"host": "local-syr-local", "port": 8099},
        }
    }


def card_resources(hass: HomeAssistant) -> list[tuple[str, str]]:
    return [
        (item["type"], item["url"])
        for item in hass.data[LOVELACE_DATA].resources.async_items()
        if item["url"].startswith(CARD_URL)
    ]


def current_card() -> tuple[str, str]:
    return ("module", f"{CARD_URL}?v={card_digest()}")


async def test_dashboard_card_is_served_and_loaded(
    hass: HomeAssistant,
    hass_client,
    hass_ws_client,
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
) -> None:
    await setup(hass, config_entry)

    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "lovelace/resources"})
    listed = (await client.receive_json())["result"]
    assert [(item["type"], item["url"]) for item in listed] == [current_card()]
    assert not any(CARD_URL in url for url in hass.data[DATA_EXTRA_MODULE_URL].urls)

    response = await (await hass_client()).get(current_card()[1])
    assert response.status == 200
    assert 'customElements.define("syr-local-card"' in await response.text()


OTHER_RESOURCE = {"id": "other", "type": "module", "url": "/hacsfiles/other-card.js"}


@pytest.mark.parametrize(
    "stored",
    [
        [{"id": "a", "type": "module", "url": f"{CARD_URL}?v=old"}],
        [{"id": "a", "type": "module", "url": CARD_URL}],
        [{"id": "a", "type": "js", "url": f"{CARD_URL}?v={card_digest()}"}],
        [
            {"id": "a", "type": "module", "url": CARD_URL},
            {"id": "b", "type": "module", "url": f"{CARD_URL}?v={card_digest()}"},
            {"id": "c", "type": "js", "url": f"{CARD_URL}?v=old"},
        ],
    ],
)
async def test_stored_card_resource_is_updated_in_place(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
    stored: list[dict[str, str]],
) -> None:
    hass_storage["lovelace_resources"] = {
        "version": 1,
        "key": "lovelace_resources",
        "data": {"items": [OTHER_RESOURCE, *stored]},
    }
    await setup(hass, config_entry)

    kind, url = current_card()
    assert hass.data[LOVELACE_DATA].resources.async_items() == [
        OTHER_RESOURCE,
        {"id": "a", "type": kind, "url": url},
    ]


async def test_card_falls_back_to_a_page_script_with_yaml_resources(
    hass: HomeAssistant, mock_get_state: AsyncMock, config_entry: MockConfigEntry
) -> None:
    assert await async_setup_component(hass, "lovelace", {"lovelace": {"resource_mode": "yaml"}})
    await setup(hass, config_entry)

    assert current_card()[1] in hass.data[DATA_EXTRA_MODULE_URL].urls
    assert card_resources(hass) == []
    assert await hass.config_entries.async_remove(config_entry.entry_id)


async def test_card_resource_lives_as_long_as_the_last_entry(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    mock_get_state: AsyncMock,
    config_entry: MockConfigEntry,
) -> None:
    hass_storage["lovelace_resources"] = {
        "version": 1,
        "key": "lovelace_resources",
        "data": {"items": [OTHER_RESOURCE]},
    }
    second = MockConfigEntry(
        domain=DOMAIN, unique_id="555", data={"host": "other", "port": 8099}
    )
    await setup(hass, config_entry)
    second.add_to_hass(hass)

    await hass.config_entries.async_remove(second.entry_id)
    assert card_resources(hass) == [current_card()]

    await hass.config_entries.async_remove(config_entry.entry_id)
    assert hass.data[LOVELACE_DATA].resources.async_items() == [OTHER_RESOURCE]

    # Adding the integration again must not need a restart.
    again = MockConfigEntry(domain=DOMAIN, unique_id=SERIAL, data=dict(config_entry.data))
    await setup(hass, again)
    assert card_resources(hass) == [current_card()]
