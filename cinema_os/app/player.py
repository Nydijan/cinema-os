"""Filme starten: Apple TV per Deep-Link, Prime Video per ASIN, Discs über den AV-Receiver."""
from __future__ import annotations

import asyncio
import json
import logging
import re

import httpx

from . import ha

log = logging.getLogger("cinema_os.player")

DEFAULTS = {
    "apple_media": "", "apple_remote": "", "avr": "", "avr_input_apple": "", "avr_input_disc": "",
    "prime_select": True, "wake_wait": 6, "scene": "",
    # Cinema Mode: Lampen (kommagetrennt), die im Film ausgehen, Pausenlicht, Nachtlicht nach Sonnenuntergang
    "kino_licht": False, "kino_aus": "", "kino_pause": "", "kino_pause_pct": 10, "kino_nacht_pct": 0,
}
ASIN_RE = re.compile(r"^B0[0-9A-Z]{8}$")


def load(db) -> dict:
    try:
        saved = json.loads(db.meta_get("player") or "{}")
    except ValueError:
        saved = {}
    return {**DEFAULTS, **saved}


def save(db, data: dict) -> None:
    cfg = load(db)
    for k, default in DEFAULTS.items():
        if k in data:
            v = data[k]
            if isinstance(default, bool):
                v = str(v).lower() in ("1", "true", "on", "ja")
            elif isinstance(default, int):
                try:
                    v = max(0, min(100 if k.endswith("_pct") else 30, int(v)))
                except (TypeError, ValueError):
                    v = default
            else:
                v = str(v or "").strip()
            cfg[k] = v
        elif isinstance(default, bool):
            cfg[k] = False                      # nicht angehakte Checkbox
    db.meta_set("player", json.dumps(cfg))


async def suggest(cfg: dict) -> dict:
    """Füllt leere Geräte-Einstellungen mit naheliegenden Entitäten aus Home Assistant."""
    try:
        all_states = await ha.states()
    except ha.HAError:
        return cfg
    cfg = dict(cfg)
    players = [s for s in all_states if s["entity_id"].startswith("media_player.")]
    if not cfg["apple_media"]:
        apple = [s for s in players if "Prime Video" in (s["attributes"].get("source_list") or [])
                 and "apple" in s["entity_id"]]
        if apple:
            cfg["apple_media"] = apple[0]["entity_id"]
    if cfg["apple_media"] and not cfg["apple_remote"]:
        rid = "remote." + cfg["apple_media"].split(".", 1)[1]
        if any(s["entity_id"] == rid for s in all_states):
            cfg["apple_remote"] = rid
    if not cfg["avr"]:
        avr = [s for s in players if any(re.search(r"blu-?ray|dvd", x, re.I)
                                         for x in (s["attributes"].get("source_list") or []))]
        # Denon-Receiver erscheinen zweimal (Steuerung und HEOS). Nur die Steuerung kann einschalten (Merkmal 128).
        avr.sort(key=lambda s: not (s["attributes"].get("supported_features") or 0) & 128)
        if avr:
            cfg["avr"] = avr[0]["entity_id"]
    if cfg["avr"]:
        src = next((s["attributes"].get("source_list") or [] for s in players if s["entity_id"] == cfg["avr"]), [])
        if not cfg["avr_input_disc"]:
            cfg["avr_input_disc"] = next((x for x in src if re.search(r"uhd|blu-?ray", x, re.I)), "") or \
                next((x for x in src if re.search(r"dvd", x, re.I)), "")
        if not cfg["avr_input_apple"]:
            cfg["avr_input_apple"] = next((x for x in src if re.search(r"apple", x, re.I)), "")
    return cfg


# ---------------- Links ----------------
from . import linkfinder


def normalize_link(text: str) -> str:
    """Eingefügten Link in einen startbaren umwandeln. Unbekanntes wird verworfen (leer)."""
    text = (text or "").strip()
    if not text:
        return ""
    if ASIN_RE.match(text.upper()):
        return f"https://app.primevideo.com/detail?asin={text.upper()}"
    m = re.match(r"https?://(?:www\.)?([^/?#]+)", text)
    host = (m.group(1).lower() if m else "")
    if host == "tv.apple.com" and "umc." in text:
        return text.split("?")[0].split("#")[0]
    if host.endswith("amazon.de") or host.endswith("amazon.com") or host.endswith("primevideo.com"):
        a = re.search(r"(?:asin=|/detail/|/dp/|/gp/product/|/gp/video/detail/)([A-Z0-9]{10})", text, re.I)
        if a and ASIN_RE.match(a.group(1).upper()):
            return f"https://app.primevideo.com/detail?asin={a.group(1).upper()}"
    if host in ("itunes.apple.com", "apps.apple.com") and re.search(r"/id\d+", text):
        return text.split("?")[0]               # wird beim Abspielen in einen tv.apple.com-Link aufgelöst
    return ""


def prime_link(edition: dict) -> str | None:
    sid = (edition.get("store_id") or "").strip()
    return f"https://app.primevideo.com/detail?asin={sid}" if ASIN_RE.match(sid) else None


async def resolve(db, movie: dict, edition: dict) -> str | None:
    """Link zum Abspielen: gespeichert → Store-ID/ASIN aus dem Beleg → Katalogsuche. Funde werden gemerkt."""
    link = edition.get("deep_link") or ""
    if link and "itunes.apple.com" not in link:
        return link
    store_id = edition.get("store_id") or ""
    if link:
        sid = re.search(r"/id(\d+)", link)
        store_id = sid.group(1) if sid else store_id
    found = None
    async with httpx.AsyncClient(timeout=10) as client:
        if edition["source"] == "amazon":
            found = prime_link(edition) or None
            if not found:
                asin = await linkfinder.find("amazon", [movie["title"], movie.get("original_title")],
                                             movie.get("year"), movie.get("tmdb_id"), client, media=movie.get("media", "movie"))
                found = f"https://app.primevideo.com/detail?asin={asin}" if asin else None
        elif edition["source"] == "apple":
            try:
                found = await linkfinder.apple_from_store_id(client, store_id, movie.get("media", "movie"))
            except httpx.HTTPError as e:
                log.info("Store-ID %s: %s", store_id, e)
            if not found:
                found = await linkfinder.find("apple", [movie["title"], movie.get("original_title")],
                                              movie.get("year"), movie.get("tmdb_id"), client, media=movie.get("media", "movie"))
    if found:
        db.update_edition(edition["id"], {"deep_link": found})
    return found


# ---------------- Starten ----------------
def playable(edition: dict) -> bool:
    if edition["kind"] == "leihe":
        return False
    if edition["source"] in ("apple", "amazon"):
        return True
    return edition["source"] in ("uhd", "bluray", "dvd")


def best_edition(movie: dict) -> dict | None:
    order = {"apple": 0, "amazon": 1, "uhd": 2, "bluray": 3, "dvd": 4}
    eds = [e for e in movie.get("editions", []) if playable(e)]
    # Streaming vor Disc (läuft ohne Aufstehen), dann 4K, dann Apple vor Prime
    eds.sort(key=lambda e: (e["kind"] != "kauf", e["source"] not in ("apple", "amazon"),
                            0 if e.get("video") == "4K" else 1, order.get(e["source"], 9)))
    return eds[0] if eds else None


async def start(db, movie: dict, edition: dict, kino=None) -> str:
    """Startet die Wiedergabe. Gibt eine kurze Meldung für die Oberfläche zurück."""
    cfg = load(db)
    if not cfg["apple_media"] or not cfg["avr"]:
        cfg = await suggest(cfg)          # ohne gespeichertes Setup: naheliegende Geräte nehmen
    disc = edition["source"] in ("uhd", "bluray", "dvd")
    if disc:
        if not cfg["avr"] or not cfg["avr_input_disc"]:
            raise ha.HAError("Für Discs zuerst AV-Receiver und Disc-Eingang unter Setup → Wiedergabe wählen.")
        try:
            await ha.call("media_player", "turn_on", {"entity_id": cfg["avr"]})
        except ha.HAError as e:
            raise ha.HAError(f"Der Receiver lässt sich nicht einschalten. Unter Setup → Wiedergabe den anderen Eintrag wählen? ({e})") from e
        await asyncio.sleep(1.5)
        await ha.call("media_player", "select_source", {"entity_id": cfg["avr"], "source": cfg["avr_input_disc"]})
        await _scene(cfg)
        if kino:
            await kino.begin(movie, edition, cfg, None)
        return f"Receiver auf „{cfg['avr_input_disc']}“ – Disc einlegen und los."
    if not cfg["apple_media"]:
        raise ha.HAError("Zuerst das Apple TV unter Setup → Wiedergabe wählen.")
    link = await resolve(db, movie, edition)
    if not link:
        if edition["source"] == "amazon":
            raise ha.HAError("Für diese Version fehlt der Prime-Link. In Prime Video beim Film „Teilen“ "
                             "und den Link unter „Bearbeiten“ bei „Abspiel-Link“ einfügen.")
        raise ha.HAError("Kein Apple-TV-Link gefunden. In der Apple-TV-App beim Film „Teilen → Link kopieren“ "
                         "und unter „Bearbeiten“ bei „Abspiel-Link“ einfügen.")
    if not await kino.begin(movie, edition, cfg, link):
        return "Startet schon …"
    return "Wird gestartet …"


async def _run(cfg: dict, link: str, prime: bool, say=lambda text: None) -> None:
    """Startfolge. Fehler gehen an den Aufrufer (Cinema Mode), der sie anzeigt."""
    before = await ha.state(cfg["apple_media"])
    asleep = not before or before.get("state") in ("off", "standby", "unavailable", "unknown")
    say("Apple TV wird eingeschaltet …" if asleep else "Film wird geöffnet …")
    await ha.call("media_player", "turn_on", {"entity_id": cfg["apple_media"]})
    if cfg["avr"] and cfg["avr_input_apple"]:
        try:
            await ha.call("media_player", "select_source", {"entity_id": cfg["avr"], "source": cfg["avr_input_apple"]})
        except ha.HAError as e:
            log.info("Receiver-Eingang nicht gesetzt: %s", e)
    await asyncio.sleep(cfg["wake_wait"] if asleep else 1.5)
    say("Film wird geöffnet …")
    await ha.call("media_player", "play_media", {"entity_id": cfg["apple_media"], "media_content_type": "url",
                                                 "media_content_id": link})
    if prime and cfg["prime_select"] and cfg["apple_remote"]:
        await asyncio.sleep(6)
        await ha.call("remote", "send_command", {"entity_id": cfg["apple_remote"], "command": "select"})
    await _scene(cfg)
    log.info("Gestartet: %s", link)


async def _scene(cfg: dict) -> None:
    if cfg["scene"]:
        domain = cfg["scene"].split(".", 1)[0]
        try:
            await ha.call(domain, "turn_on", {"entity_id": cfg["scene"]})
        except ha.HAError as e:
            log.info("Szene nicht gestartet: %s", e)
