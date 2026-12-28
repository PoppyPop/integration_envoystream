"""Tests for setting up, refreshing and unloading the envoystream entry."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.envoystream.const import DOMAIN

from .conftest import MOCK_SERIAL
from .conftest import register_envoy

EXPECTED_UNIQUE_IDS = {
    f"{MOCK_SERIAL}_production",
    f"{MOCK_SERIAL}_production_phase_1",
    f"{MOCK_SERIAL}_net-consumption",
    f"{MOCK_SERIAL}_net-consumption_phase_1",
    f"{MOCK_SERIAL}_total_consumption",
    f"{MOCK_SERIAL}_total_consumption_phase_1",
    f"{MOCK_SERIAL}_token_expiration",
}


def _entity_id(hass: HomeAssistant, unique_id: str) -> str | None:
    """Resolve a sensor entity id from its unique id."""
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)


async def _setup(hass: HomeAssistant, entry_data: dict[str, Any]) -> MockConfigEntry:
    """Create the config entry and wait for the integration to load."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=MOCK_SERIAL, data=entry_data)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_creates_one_sensor_per_reading(
    hass: HomeAssistant,
    envoy_mock: AiohttpClientMocker,
    entry_data: dict[str, Any],
) -> None:
    """Every reading plus the token sensor is registered."""
    entry = await _setup(hass, entry_data)

    assert entry.state is ConfigEntryState.LOADED
    registry = er.async_get(hass)
    unique_ids = {
        item.unique_id
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    }

    assert unique_ids == EXPECTED_UNIQUE_IDS


async def test_sensor_states(
    hass: HomeAssistant,
    envoy_mock: AiohttpClientMocker,
    entry_data: dict[str, Any],
) -> None:
    """Readings become power sensors and consumption is the derived total."""
    await _setup(hass, entry_data)

    production = hass.states.get(_entity_id(hass, f"{MOCK_SERIAL}_production"))
    net = hass.states.get(_entity_id(hass, f"{MOCK_SERIAL}_net-consumption"))
    total = hass.states.get(_entity_id(hass, f"{MOCK_SERIAL}_total_consumption"))

    assert production is not None
    assert production.state == "1000.0"
    assert production.attributes["unit_of_measurement"] == "W"
    assert production.attributes["device_class"] == "power"
    assert net is not None
    assert net.state == "-200.0"
    assert total is not None
    assert total.state == "800.0"


async def test_token_expiration_sensor(
    hass: HomeAssistant,
    envoy_mock: AiohttpClientMocker,
    entry_data: dict[str, Any],
) -> None:
    """The diagnostic sensor exposes the token expiry as a timestamp."""
    await _setup(hass, entry_data)

    token_sensor = hass.states.get(_entity_id(hass, f"{MOCK_SERIAL}_token_expiration"))

    assert token_sensor is not None
    assert token_sensor.attributes["device_class"] == "timestamp"
    assert token_sensor.state not in ("unknown", "unavailable")


async def test_coordinator_refresh_updates_state(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    entry_data: dict[str, Any],
) -> None:
    """A new reading from the Envoy is pushed to the sensor state."""
    register_envoy(aioclient_mock)
    entry = await _setup(hass, entry_data)

    entity_id = _entity_id(hass, f"{MOCK_SERIAL}_production")
    assert hass.states.get(entity_id).state == "1000.0"

    coordinator = hass.data[DOMAIN][entry.entry_id]
    coordinator.envoy_reader.get_datas = AsyncMock(
        return_value={
            "production": 2500.0,
            "net-consumption": -500.0,
            "total_consumption": 2000.0,
        }
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(entity_id).state == "2500.0"
    total = hass.states.get(_entity_id(hass, f"{MOCK_SERIAL}_total_consumption"))
    assert total.state == "2000.0"


async def test_unload_entry(
    hass: HomeAssistant,
    envoy_mock: AiohttpClientMocker,
    entry_data: dict[str, Any],
) -> None:
    """Unloading tears the coordinator down and cleans ``hass.data``."""
    entry = await _setup(hass, entry_data)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    assert entry.entry_id not in hass.data[DOMAIN]
