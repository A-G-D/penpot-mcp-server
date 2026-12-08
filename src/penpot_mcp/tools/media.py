"""Media asset and font tools."""

from __future__ import annotations

import httpx

from penpot_mcp.services.api import api, validate_external_media_url
from penpot_mcp.services.changes import font_variant_id, new_uuid
from penpot_mcp.services.db import db

MAX_FONT_BYTES = 20 * 1024 * 1024
FONT_WEIGHTS = (100, 200, 300, 400, 500, 600, 700, 800, 900, 950)
FONT_MTYPES = {
    b"\x00\x01\x00\x00": "font/ttf",
    b"OTTO": "font/otf",
    b"wOFF": "font/woff",
    b"wOF2": "font/woff2",
}


async def list_media_assets(file_id: str) -> list[dict]:
    """List all media assets (images) in a file.

    Args:
        file_id: The file UUID.
    """
    rows = await db.list_media_assets(file_id)
    return [
        {
            "id": str(r["id"]),
            "name": r["name"],
            "width": r["width"],
            "height": r["height"],
            "mtype": r["mtype"],
            "is_local": r["is_local"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]


async def list_fonts(team_id: str) -> list[dict]:
    """List custom fonts uploaded to a team.

    Args:
        team_id: The team UUID.
    """
    rows = await db.list_fonts(team_id)
    return [
        {
            "font_id": str(r["font_id"]),
            "font_family": r["font_family"],
            "font_weight": r["font_weight"],
            "font_style": r["font_style"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]


async def upload_media(file_id: str, name: str, url: str) -> dict:
    """Upload an image to a file from a URL.

    Args:
        file_id: The file UUID.
        name: Name for the media asset.
        url: Public URL of the image to upload.
    """
    safe_url = validate_external_media_url(url)
    return await api.upload_media(file_id, name, safe_url)


async def _fetch_font(url: str) -> bytes:
    safe_url = validate_external_media_url(url, resolve_dns=True)
    data = bytearray()
    async with (
        httpx.AsyncClient(follow_redirects=False) as client,
        client.stream("GET", safe_url) as resp,
    ):
        resp.raise_for_status()
        async for chunk in resp.aiter_bytes():
            data += chunk
            if len(data) > MAX_FONT_BYTES:
                raise ValueError(f"Font file is larger than {MAX_FONT_BYTES} bytes")
    return bytes(data)


async def upload_font(
    team_id: str,
    font_family: str,
    url: str,
    font_weight: str = "400",
    font_style: str = "normal",
) -> dict:
    """Upload a font file from a URL to a team as a variant of a custom font."""
    weight = int(font_weight)
    if weight not in FONT_WEIGHTS or font_style not in ("normal", "italic"):
        raise ValueError("font_weight must be 100 to 900 or 950, font_style normal or italic")

    data = await _fetch_font(url)
    mtype = FONT_MTYPES.get(data[:4])
    if not mtype:
        raise ValueError("Not a TTF, OTF, WOFF or WOFF2 font file")

    font_id = new_uuid()
    for variant in await api.command("get-font-variants", {"team-id": team_id}):
        if variant["font-family"].lower() == font_family.lower():
            font_id, font_family = variant["font-id"], variant["font-family"]
            if (int(variant["font-weight"]), variant["font-style"]) == (weight, font_style):
                raise ValueError(f"{font_family} already has a {font_style} {weight} variant")

    await api.create_font_variant(team_id, font_id, font_family, weight, font_style, mtype, data)
    font_id = f"custom-{font_id}"
    return {
        "font_id": font_id,
        "font_family": font_family,
        "font_variant_id": font_variant_id(font_id, str(weight), font_style),
    }
