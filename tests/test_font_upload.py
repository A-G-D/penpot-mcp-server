"""Custom font upload (Penpot, DNS and the font host are mocked)."""

from __future__ import annotations

import base64
import json
import socket
from functools import partial
from unittest.mock import AsyncMock

import httpx
import pytest

from penpot_mcp.services.api import PenpotAPI
from penpot_mcp.tools import media

TEAM_ID = "44444444-4444-4444-8444-444444444444"
FONT_ID = "55555555-5555-4555-8555-555555555555"
URL = "https://fonts.example.com/brand.ttf"
HOSTS = {"fonts.example.com": "93.184.216.34", "intranet.example.com": "10.0.0.5"}
TTF = b"\x00\x01\x00\x00" + bytes(64)
ACME_REGULAR = {"font-id": FONT_ID, "font-family": "Acme Grotesk", "font-weight": 400, "font-style": "normal"}


@pytest.fixture
def served() -> httpx.Response:
    return httpx.Response(200, content=TTF)


@pytest.fixture
def penpot(monkeypatch: pytest.MonkeyPatch, served: httpx.Response) -> AsyncMock:
    create_font_variant = AsyncMock()
    transport = httpx.MockTransport(lambda request: served)
    monkeypatch.setattr(media.api, "command", AsyncMock(return_value=[ACME_REGULAR]))
    monkeypatch.setattr(media.api, "create_font_variant", create_font_variant)
    monkeypatch.setattr(httpx, "AsyncClient", partial(httpx.AsyncClient, transport=transport))
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **_: [(None, None, None, "", (HOSTS[host], port))])
    monkeypatch.setattr(media, "MAX_FONT_BYTES", len(TTF))
    return create_font_variant


async def test_upload_sends_the_fetched_file_to_penpot(penpot: AsyncMock) -> None:
    result = await media.upload_font(TEAM_ID, "Brand Sans", URL, "700", "italic")

    font_id = penpot.call_args.args[1]
    penpot.assert_awaited_once_with(TEAM_ID, font_id, "Brand Sans", 700, "italic", "font/ttf", TTF)
    assert result == {
        "font_id": f"custom-{font_id}",
        "font_family": "Brand Sans",
        "font_variant_id": "italic-700",
    }


async def test_upload_joins_the_font_of_an_existing_family(penpot: AsyncMock) -> None:
    result = await media.upload_font(TEAM_ID, "acme grotesk", URL, "700")

    assert result["font_id"] == f"custom-{FONT_ID}"
    assert penpot.call_args.args[1:3] == (FONT_ID, "Acme Grotesk")


@pytest.mark.parametrize(
    ("args", "served", "error"),
    [
        (("Brand Sans", "https://intranet.example.com/brand.ttf"), httpx.Response(200, content=TTF), "SSRF guard"),
        (("Brand Sans", URL), httpx.Response(302, headers={"location": "http://10.0.0.5/"}), "Redirect response"),
        (("Brand Sans", URL), httpx.Response(200, content=TTF + b"\x00"), "larger than"),
        (("Brand Sans", URL), httpx.Response(200, content=b"<html>"), "Not a TTF"),
        (("Brand Sans", URL, "450"), httpx.Response(200, content=TTF), "font_weight"),
        (("Acme Grotesk", URL), httpx.Response(200, content=TTF), "already has"),
    ],
)
async def test_upload_refuses_what_it_must_not_fetch_or_store(
    penpot: AsyncMock, args: tuple[str, ...], error: str
) -> None:
    with pytest.raises((ValueError, httpx.HTTPStatusError), match=error):
        await media.upload_font(TEAM_ID, *args)

    penpot.assert_not_awaited()


async def test_create_font_variant_posts_the_bytes_as_transit() -> None:
    requests: list[httpx.Request] = []
    transport = httpx.MockTransport(lambda r: requests.append(r) or httpx.Response(200))
    api = PenpotAPI()
    api._client = httpx.AsyncClient(transport=transport, base_url="http://penpot")

    await api.create_font_variant(TEAM_ID, FONT_ID, "Brand Sans", 700, "italic", "font/ttf", TTF)

    (request,) = requests
    assert request.headers["content-type"] == "application/transit+json"
    assert json.loads(request.content) == [
        "^ ",
        "~:team-id", f"~u{TEAM_ID}",
        "~:font-id", f"~u{FONT_ID}",
        "~:font-family", "Brand Sans",
        "~:font-weight", 700,
        "~:font-style", "italic",
        "~:data", ["^ ", "font/ttf", "~b" + base64.b64encode(TTF).decode()],
    ]
