"""Tests for the envoystream config and options flows."""

from __future__ import annotations

from ipaddress import IPv4Address

import pytest
import voluptuous as vol
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.config_entries import SOURCE_USER
from homeassistant.config_entries import SOURCE_ZEROCONF
from homeassistant.const import CONF_HOST
from homeassistant.const import CONF_TOKEN
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from custom_components.envoystream.const import CONF_SERIAL_NUMBER
from custom_components.envoystream.const import CONF_UPDATE_INTERVAL
from custom_components.envoystream.const import DOMAIN

from .conftest import METERS_URL
from .conftest import MOCK_HOST
from .conftest import MOCK_SERIAL
from .conftest import make_token


def _schema_keys(result: dict) -> set[str]:
    """Return the plain field names of a form result's schema."""
    return {getattr(key, "schema", key) for key in result["data_schema"].schema}


async def test_user_step_shows_form(hass: HomeAssistant) -> None:
    """The first step asks for a host and a token."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert _schema_keys(result) == {CONF_HOST, CONF_TOKEN}


async def test_user_step_creates_entry(
    hass: HomeAssistant,
    envoy_mock: AiohttpClientMocker,
    token: str,
) -> None:
    """A reachable Envoy yields a config entry keyed by its serial number."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: MOCK_HOST, CONF_TOKEN: token}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Envoy {MOCK_SERIAL}"
    assert result["data"][CONF_SERIAL_NUMBER] == MOCK_SERIAL
    assert result["data"][CONF_HOST] == MOCK_HOST

    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1
    assert entries[0].unique_id == MOCK_SERIAL


async def test_user_step_reports_invalid_auth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    token: str,
) -> None:
    """A 401 from the Envoy is surfaced as an authentication error."""
    aioclient_mock.get(METERS_URL, status=401)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: MOCK_HOST, CONF_TOKEN: token}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


@pytest.mark.parametrize("status", [500, 404])
async def test_user_step_reports_cannot_connect(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    token: str,
    status: int,
) -> None:
    """An Envoy answering with a non-JSON error page is a connection failure."""
    aioclient_mock.get(METERS_URL, status=status, text="not json")

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: MOCK_HOST, CONF_TOKEN: token}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_step_aborts_on_duplicate_host(
    hass: HomeAssistant,
    entry_data: dict,
) -> None:
    """A second entry for a host that is already configured is refused."""
    MockConfigEntry(domain=DOMAIN, unique_id=MOCK_SERIAL, data=entry_data).add_to_hass(
        hass
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: MOCK_HOST, CONF_TOKEN: make_token()}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_updates_token(
    hass: HomeAssistant,
    envoy_mock: AiohttpClientMocker,
    entry_data: dict,
) -> None:
    """Re-authenticating replaces the stored token."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=MOCK_SERIAL, data=entry_data)
    entry.add_to_hass(hass)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=entry_data,
    )
    assert result["type"] is FlowResultType.FORM

    new_token = make_token(7200)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: MOCK_HOST, CONF_TOKEN: new_token}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_TOKEN] == new_token
    assert entry.data[CONF_SERIAL_NUMBER] == MOCK_SERIAL


async def test_options_flow_updates_token_and_interval(
    hass: HomeAssistant,
    entry_data: dict,
) -> None:
    """The options flow edits the token and the polling interval."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=MOCK_SERIAL,
        data=entry_data,
        options={CONF_UPDATE_INTERVAL: 5},
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"

    new_token = make_token(7200)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_TOKEN: new_token, CONF_UPDATE_INTERVAL: 30}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_UPDATE_INTERVAL: 30}
    assert entry.options == {CONF_UPDATE_INTERVAL: 30}
    assert entry.data[CONF_TOKEN] == new_token


async def test_zeroconf_discovery_pins_the_host(hass: HomeAssistant) -> None:
    """A discovery announcement pre-fills and locks the host field."""
    discovery = ZeroconfServiceInfo(
        ip_address=IPv4Address(MOCK_HOST),
        ip_addresses=[IPv4Address(MOCK_HOST)],
        port=443,
        hostname="envoy.local.",
        type="_enphase-envoy._tcp.local.",
        name=f"Envoy {MOCK_SERIAL}._enphase-envoy._tcp.local.",
        properties={"serialnum": MOCK_SERIAL},
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=discovery
    )

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    host_key = next(
        key
        for key in result["data_schema"].schema
        if getattr(key, "schema", key) == CONF_HOST
    )
    validator = result["data_schema"].schema[host_key]
    assert isinstance(validator, vol.In)
    assert list(validator.container) == [MOCK_HOST]


async def test_zeroconf_discovery_updates_existing_host(
    hass: HomeAssistant,
    entry_data: dict,
) -> None:
    """A known serial discovered on a new IP aborts after patching the host."""
    entry = MockConfigEntry(domain=DOMAIN, unique_id=MOCK_SERIAL, data=entry_data)
    entry.add_to_hass(hass)

    discovery = ZeroconfServiceInfo(
        ip_address=IPv4Address("192.168.1.99"),
        ip_addresses=[IPv4Address("192.168.1.99")],
        port=443,
        hostname="envoy.local.",
        type="_enphase-envoy._tcp.local.",
        name=f"Envoy {MOCK_SERIAL}._enphase-envoy._tcp.local.",
        properties={"serialnum": MOCK_SERIAL},
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=discovery
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "192.168.1.99"


async def test_zeroconf_serial_is_decoded_from_bytes(hass: HomeAssistant) -> None:
    """Zeroconf properties may arrive as bytes; the serial is still usable."""
    discovery = ZeroconfServiceInfo(
        ip_address=IPv4Address(MOCK_HOST),
        ip_addresses=[IPv4Address(MOCK_HOST)],
        port=443,
        hostname="envoy.local.",
        type="_enphase-envoy._tcp.local.",
        name=f"Envoy {MOCK_SERIAL}._enphase-envoy._tcp.local.",
        properties={"serialnum": MOCK_SERIAL.encode()},
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=discovery
    )

    assert result["type"] is FlowResultType.FORM
    assert result["flow_id"] is not None
    assert (
        hass.config_entries.flow.async_progress_by_handler(DOMAIN)[0]["context"][
            "unique_id"
        ]
        == MOCK_SERIAL
    )
