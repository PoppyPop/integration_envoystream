"""Unit tests for EnvoyReader, the local Envoy REST client."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC
from datetime import datetime
import time
from types import TracebackType
from typing import Any

import aiohttp
from multidict import CIMultiDict
from multidict import CIMultiDictProxy
import pytest
from yarl import URL

from custom_components.envoystream.envoy_reader import EnvoyReader

from .conftest import INFO_URL
from .conftest import METERS_URL
from .conftest import MOCK_FIRMWARE
from .conftest import MOCK_INFO_XML
from .conftest import MOCK_METERS
from .conftest import MOCK_READINGS
from .conftest import MOCK_SERIAL
from .conftest import READINGS_URL
from .conftest import make_token


class FakeResponse:
    """Stand-in for the ``aiohttp.ClientResponse`` handed out by ``FakeSession``."""

    def __init__(
        self,
        *,
        status: int = 200,
        json: Any = None,
        text: str | None = None,
    ) -> None:
        """Store the canned answer for one endpoint."""
        self.status = status
        self._json = json
        self._text = text

    def raise_for_status(self) -> None:
        """Mimic the error aiohttp raises for a non-success answer."""
        if self.status < 400:
            return
        raise aiohttp.ClientResponseError(
            aiohttp.RequestInfo(
                URL("https://envoy.invalid/"),
                "GET",
                CIMultiDictProxy(CIMultiDict()),
                URL("https://envoy.invalid/"),
            ),
            history=(),
            status=self.status,
        )

    async def json(self, content_type: str | None = None) -> Any:
        """Return the canned JSON body."""
        return self._json

    async def text(self) -> str:
        """Return the canned text body."""
        return self._text or ""


class FakeGet:
    """Awaitable-as-context-manager returned by ``FakeSession.get``."""

    def __init__(self, response: FakeResponse) -> None:
        """Wrap the response the caller should see."""
        self._response = response

    async def __aenter__(self) -> FakeResponse:
        """Hand out the response."""
        return self._response

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Leave the response untouched."""


class FakeSession:
    """Minimal ``aiohttp.ClientSession`` replacement that stays off the network.

    ``EnvoyReader`` only ever calls ``get`` and uses the result as an async
    context manager, so that is all this fake has to provide. Every call is
    recorded in ``calls`` so tests can assert what was requested.
    """

    def __init__(self, responses: Mapping[str, FakeResponse]) -> None:
        """Serve ``responses`` keyed by the exact URL ``EnvoyReader`` builds."""
        self.responses = dict(responses)
        self.calls: list[tuple[str, dict[str, str]]] = []

    def get(self, url: str, headers: dict[str, str] | None = None) -> FakeGet:
        """Record the request and return its canned answer."""
        self.calls.append((str(url), dict(headers or {})))
        if url not in self.responses:
            raise AssertionError(f"unexpected request to {url}")
        return FakeGet(self.responses[url])


def make_session(
    *,
    meters: Any = None,
    readings: Any = None,
    info: str | None = None,
    status: int = 200,
) -> FakeSession:
    """Return a ``FakeSession`` answering the three endpoints EnvoyReader uses."""
    data: dict[str, Any] = {
        METERS_URL: MOCK_METERS if meters is None else meters,
        READINGS_URL: MOCK_READINGS if readings is None else readings,
    }
    return FakeSession(
        {
            **{
                url: FakeResponse(status=status, json=body)
                for url, body in data.items()
            },
            INFO_URL: FakeResponse(
                status=status, text=MOCK_INFO_XML if info is None else info
            ),
        }
    )


def test_host_is_lowercased() -> None:
    """A mixed-case hostname is normalised."""
    assert EnvoyReader("Enphase.Local").host == "enphase.local"


def test_ipv6_host_is_bracketed() -> None:
    """IPv6 literals are wrapped so they can be used in a URL."""
    assert EnvoyReader("fe80::1234").host == "[fe80::1234]"


def test_token_expiry_is_decoded() -> None:
    """The token expiry is decoded without verifying the signature."""
    expires_in = 3600
    expires_at = datetime.fromtimestamp(int(time.time()) + expires_in, tz=UTC)
    reader = EnvoyReader("envoy.local", enlighten_token=make_token(expires_in))

    assert reader.token_expiration_date == datetime.fromtimestamp(
        int(expires_at.timestamp()), tz=UTC
    )


def test_token_expiry_without_token() -> None:
    """No token means no expiry date."""
    assert EnvoyReader("envoy.local").token_expiration_date is None


async def test_get_meters_is_cached() -> None:
    """Meter discovery only hits the Envoy once."""
    session = make_session()
    reader = EnvoyReader("192.168.1.50")

    first = await reader.get_meters(session)  # type: ignore[arg-type]
    second = await reader.get_meters(session)  # type: ignore[arg-type]

    assert first == {"1001": "production", "1002": "net-consumption"}
    assert first is second
    assert [url for url, _ in session.calls] == [METERS_URL]


async def test_get_datas_adds_total_consumption() -> None:
    """Production and net-consumption roll up into a total, per phase too."""
    reader = EnvoyReader("192.168.1.50")

    data = await reader.get_datas(make_session())  # type: ignore[arg-type]

    assert data == {
        "production": 1000.0,
        "production_phase_1": 1000.0,
        "net-consumption": -200.0,
        "net-consumption_phase_1": -200.0,
        "total_consumption": 800.0,
        "total_consumption_phase_1": 800.0,
    }


async def test_get_datas_ignores_unknown_meters() -> None:
    """Readings for meters that were never discovered are dropped."""
    readings = [
        *MOCK_READINGS,
        {
            "eid": "9999",
            "instantaneousDemand": 42.0,
            "channels": [{"eid": "9999-c1", "instantaneousDemand": 42.0}],
        },
    ]
    reader = EnvoyReader("192.168.1.50")

    data = await reader.get_datas(make_session(readings=readings))  # type: ignore[arg-type]

    assert "9999" not in data
    assert data["total_consumption"] == 800.0


async def test_get_meters_raises_on_unauthorized() -> None:
    """A 401 from the Envoy reaches the caller as a ClientResponseError."""
    reader = EnvoyReader("192.168.1.50", enlighten_token=make_token())

    with pytest.raises(aiohttp.ClientResponseError) as err:
        await reader.get_datas(make_session(status=401))  # type: ignore[arg-type]

    assert err.value.status == 401


async def test_token_is_sent_as_bearer() -> None:
    """Every request carries the Enlighten token in an Authorization header."""
    session = make_session()
    reader = EnvoyReader("192.168.1.50", enlighten_token=make_token())

    await reader.get_meters(session)  # type: ignore[arg-type]

    assert session.calls[0][1] == {"Authorization": f"Bearer {reader.enlighten_token}"}


async def test_get_full_serial_number() -> None:
    """Serial number and firmware version are parsed out of info.json."""
    session = make_session()
    reader = EnvoyReader("192.168.1.50")

    serial, firmware = await reader.get_full_serial_number(session)  # type: ignore[arg-type]

    assert serial == MOCK_SERIAL
    assert firmware == MOCK_FIRMWARE
    assert reader.enlighten_serial_num == MOCK_SERIAL
    assert reader.firmware_version == MOCK_FIRMWARE


async def test_get_full_serial_number_without_device() -> None:
    """info.json without a <device> node is rejected."""
    reader = EnvoyReader("192.168.1.50")

    with pytest.raises(ValueError, match="Device information not found"):
        await reader.get_full_serial_number(  # type: ignore[arg-type]
            make_session(info="<envoy_info></envoy_info>")
        )


async def test_get_full_serial_number_without_serial() -> None:
    """info.json without a serial number is rejected."""
    reader = EnvoyReader("192.168.1.50")

    with pytest.raises(ValueError, match="Serial number not found"):
        await reader.get_full_serial_number(  # type: ignore[arg-type]
            make_session(
                info="<envoy_info><device><software>D8</software></device></envoy_info>"
            )
        )


async def test_info_url_is_used() -> None:
    """The serial lookup goes to the documented info.json path."""
    session = make_session()
    reader = EnvoyReader("192.168.1.50")

    await reader.get_full_serial_number(session)  # type: ignore[arg-type]

    assert [url for url, _ in session.calls] == [INFO_URL]
