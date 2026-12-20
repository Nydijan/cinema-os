"""Wertungen von OMDb (IMDb, Rotten Tomatoes, Metacritic). Kostenloser Schlüssel: omdbapi.com/apikey.aspx"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx

log = logging.getLogger("cinema_os.omdb")
FRESH = timedelta(days=30)
RETRY = timedelta(days=1)


def stale(data: dict | None) -> bool:
    if not data or not data.get("fetched"):
        return True
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(data["fetched"])
    except ValueError:
        return True
    return age > (RETRY if data.get("error") else FRESH)


async def ratings(imdb_id: str, key: str) -> dict:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        async with httpx.AsyncClient(timeout=6) as c:
            r = await c.get("https://www.omdbapi.com/", params={"i": imdb_id, "apikey": key})
        d = r.json()
    except (httpx.HTTPError, ValueError) as e:
        log.info("OMDb %s: %s", imdb_id, e)
        return {"fetched": now, "error": type(e).__name__}
    if d.get("Response") != "True":
        log.info("OMDb %s: %s", imdb_id, d.get("Error"))
        return {"fetched": now, "error": (d.get("Error") or "unbekannt")[:80]}
    out = {"fetched": now}
    if d.get("imdbRating") not in (None, "N/A"):
        out["imdb"] = d["imdbRating"]
    if d.get("imdbVotes") not in (None, "N/A"):
        out["votes"] = d["imdbVotes"]
    for x in d.get("Ratings") or []:
        if x.get("Source") == "Rotten Tomatoes":
            out["rt"] = x.get("Value")
        if x.get("Source") == "Metacritic":
            out["mc"] = (x.get("Value") or "").split("/")[0]
    return out
