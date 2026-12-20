"""Zugriff auf Home Assistant über die Supervisor-Core-API (homeassistant_api: true)."""
from __future__ import annotations

import logging

import httpx

from .mqtt import supervisor_token

log = logging.getLogger("cinema_os.ha")
BASE = "http://supervisor/core/api"


class HAError(Exception):
    pass


def available() -> bool:
    return bool(supervisor_token())


async def _request(method: str, path: str, json: dict | None = None, timeout: float = 15) -> object:
    token = supervisor_token()
    if not token:
        raise HAError("Keine Verbindung zu Home Assistant (nur innerhalb der App verfügbar).")
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.request(method, BASE + path, json=json, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as e:
        raise HAError(f"Home Assistant nicht erreichbar: {e}") from e
    if r.status_code >= 400:
        raise HAError(f"Home Assistant meldet {r.status_code}: {r.text[:200]}")
    return r.json() if r.content else None


async def states() -> list[dict]:
    return await _request("GET", "/states")  # type: ignore[return-value]


async def state(entity_id: str) -> dict | None:
    try:
        return await _request("GET", f"/states/{entity_id}")  # type: ignore[return-value]
    except HAError:
        return None


async def call(domain: str, service: str, data: dict, response: bool = False, timeout: float = 15):
    path = f"/services/{domain}/{service}" + ("?return_response" if response else "")
    result = await _request("POST", path, json=data, timeout=timeout)
    if response and isinstance(result, dict):
        return result.get("service_response")
    return result
