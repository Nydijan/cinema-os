"""Discs erfassen: Barcode (EAN) nachschlagen und Regalfotos über Home Assistant AI Task auslesen."""
from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

import httpx

from . import ha
from .receipts import disc_format

log = logging.getLogger("cinema_os.scan")
MEDIA_DIR = Path(os.environ.get("CINEMA_MEDIA", "/media/cinema_os"))


def valid_ean(code: str) -> str | None:
    code = re.sub(r"\D", "", code or "")
    if len(code) == 12:
        code = "0" + code                       # UPC-A → EAN-13
    if len(code) not in (8, 13):
        return None
    digits = [int(c) for c in code]
    check = digits.pop()
    weights = [3, 1] * 7 if len(code) == 8 else [1, 3] * 7
    total = sum(d * w for d, w in zip(digits, weights))
    return code if (10 - total % 10) % 10 == check else None


def guess_format(title: str) -> dict:
    """Format aus dem Produktnamen; Händler schreiben es nicht immer in eckige Klammern."""
    fmt = disc_format(title) or disc_format(f"[{title}]")
    if fmt:
        return fmt
    return {"source": "bluray", "video": "HD", "steelbook": bool(re.search(r"steel\s*book", title, re.I)),
            "media": "movie"}


async def lookup(ean: str, ean_search_token: str = "") -> dict | None:
    """Produktname zur EAN. Erst EAN-Search (mit eigenem Schlüssel), sonst UPCitemdb (frei, ~100/Tag)."""
    async with httpx.AsyncClient(timeout=10) as c:
        if ean_search_token:
            try:
                r = await c.get("https://api.ean-search.org/api",
                                params={"token": ean_search_token, "op": "barcode-lookup", "ean": ean, "format": "json"})
                data = r.json()
                if isinstance(data, list) and data and data[0].get("name"):
                    return {"title": data[0]["name"], "via": "EAN-Search"}
            except (httpx.HTTPError, ValueError) as e:
                log.info("EAN-Search: %s", e)
        try:
            r = await c.get("https://api.upcitemdb.com/prod/trial/lookup", params={"upc": ean})
            if r.status_code == 429:
                return {"title": None, "via": "UPCitemdb", "error": "Tageslimit der freien Datenbank erreicht"}
            items = r.json().get("items") or []
            if items and items[0].get("title"):
                return {"title": items[0]["title"], "via": "UPCitemdb"}
        except (httpx.HTTPError, ValueError) as e:
            log.info("UPCitemdb: %s", e)
    return None


def product_query(title: str) -> str:
    """'Legende [blu-ray]' → 'Legende'; entfernt Format-, Studio- und Ausgabe-Zusätze."""
    from .tmdb import clean_title
    t = re.sub(r"\b(?:Blu-?ray(?: Disc)?|4K|UHD|Ultra HD|DVD|Steelbook|BD|Disc|FSK \d+|Import)\b", " ", title, flags=re.I)
    return clean_title(t)


PROMPT = """Auf dem Foto steht ein Regal mit Filmen (Blu-ray, 4K UHD, DVD). Lies die Titel auf den Hüllen-Rücken.
Gib nur die Titel zurück, einen pro Zeile, genau so geschrieben wie auf der Hülle, ohne Nummerierung und ohne weiteren Text.
Wenn auf einer Hülle das Format erkennbar ist, häng es in eckigen Klammern an, z. B. [4K Ultra HD], [Blu-ray] oder [DVD].
Lass Titel weg, die du nicht sicher lesen kannst."""


async def read_shelf(image: bytes, filename: str, ai_task_entity: str) -> list[str]:
    if not ai_task_entity:
        raise ha.HAError("Keine KI-Aufgabe gewählt (Setup → Erfassung).")
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    ext = (Path(filename).suffix or ".jpg").lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".heic"):
        ext = ".jpg"
    name = f"regal_{int(time.time() * 1000)}{ext}"
    path = MEDIA_DIR / name
    path.write_bytes(image)
    mime = {".png": "image/png", ".webp": "image/webp", ".heic": "image/heic"}.get(ext, "image/jpeg")
    try:
        resp = await ha.call("ai_task", "generate_data", {
            "task_name": "Cinema OS Regalfoto", "entity_id": ai_task_entity, "instructions": PROMPT,
            "attachments": [{"media_content_id": f"media-source://media_source/local/cinema_os/{name}",
                             "media_content_type": mime}],
        }, response=True, timeout=180)
    finally:
        try:
            path.unlink()
        except OSError:
            pass
    text = (resp or {}).get("data") if isinstance(resp, dict) else None
    if not isinstance(text, str):
        raise ha.HAError("Die KI-Aufgabe hat keinen Text geliefert.")
    return parse_list(text)


def parse_list(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip().strip('"„“')
        if 2 <= len(line) <= 150 and line.lower() not in (t.lower() for t in out):
            out.append(line)
    return out
