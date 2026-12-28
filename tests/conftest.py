"""Shared fixtures and canned payloads for the envoystream test suite."""

from __future__ import annotations

from collections.abc import Generator
import time
from typing import Any

import jwt
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from homeassistant.const import CONF_HOST
from homeassistant.const import CONF_NAME
from homeassistant.const import CONF_TOKEN

from custom_components.envoystream.const import CONF_SERIAL_NUMBER

MOCK_HOST = "192.168.1.50"
MOCK_SERIAL = "122233445566"
MOCK_FIRMWARE = "D8.2.4228"
JWT_SECRET = "envoystream-test-secret-not-verified"

METERS_URL = f"https://{MOCK_HOST}/ivp/meters"
READINGS_URL = f"{METERS_URL}/readings"
INFO_URL = f"https://{MOCK_HOST}/info.json"

# Canned answers for the three endpoints EnvoyReader talks to.
MOCK_METERS: list[dict[str, Any]] = [
    {"eid": "1001", "measurementType": "production", "phaseCount": 1},
    {"eid": "1002", "measurementType": "net-consumption", "phaseCount": 1},
]

MOCK_READINGS: list[dict[str, Any]] = [
    {
        "eid": "1001",
        "instantaneousDemand": 1000.0,
        "channels": [{"eid": "1001-c1", "instantaneousDemand": 1000.0}],
    },
    {
        "eid": "1002",
        "instantaneousDemand": -200.0,
        "channels": [{"eid": "1002-c1", "instantaneousDemand": -200.0}],
    },
]

MOCK_INFO_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<envoy_info>
  <device>
    <sn>{MOCK_SERIAL}</sn>
    <software>{MOCK_FIRMWARE}</software>
  </device>
</envoy_info>
"""


def make_token(expires_in: int = 86_400) -> str:
    """Return a JWT the integration can decode (signature is never verified)."""
    return jwt.encode(
        {"exp": int(time.time()) + expires_in}, JWT_SECRET, algorithm="HS256"
    )


def register_envoy(
    mock: AiohttpClientMocker,
    *,
    meters: list[dict[str, Any]] | None = None,
    readings: list[dict[str, Any]] | None = None,
    info: str | None = None,
) -> None:
    """Register the Envoy REST endpoints on ``mock``, defaulting to canned data."""
    mock.get(METERS_URL, json=MOCK_METERS if meters is None else meters)
    mock.get(READINGS_URL, json=MOCK_READINGS if readings is None else readings)
    mock.get(INFO_URL, text=MOCK_INFO_XML if info is None else info)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    enable_custom_integrations: Any,
    mock_async_zeroconf: Any,
) -> Generator[None]:
    """Load ``custom_components`` in every test and keep zeroconf off the sockets.

    ``manifest.json`` declares ``zeroconf`` as a dependency, so setting up the
    config entry would otherwise build a real zeroconf instance.
    """
    yield


@pytest.fixture
def token() -> str:
    """Return a valid Enphase token expiring in one day."""
    return make_token()


@pytest.fixture
def envoy_mock(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """Return an aiohttp mock with all three Envoy endpoints answering."""
    register_envoy(aioclient_mock)
    return aioclient_mock


@pytest.fixture
def entry_data(token: str) -> dict[str, Any]:
    """Return the config entry data the flow produces for a healthy Envoy."""
    return {
        CONF_HOST: MOCK_HOST,
        CONF_TOKEN: token,
        CONF_SERIAL_NUMBER: MOCK_SERIAL,
        CONF_NAME: f"Envoy {MOCK_SERIAL}",
    }
