"""Import-Pipeline: Postfach abrufen → Belege lesen → TMDB-Abgleich → Sammlung oder Prüfliste."""
import asyncio
import imaplib
import json
import logging
import os
import re
import ssl
import unicodedata
from datetime import date, datetime, timezone

import httpx

from .receipts import maybe_receipt, parse_message, read_mbox
from .tmdb import TMDBError, clean_title, cut_in_title, is_box, poster_url, season_in_title, tv_queries, year_in_title

log = logging.getLogger("cinema_os.import")

SENDERS = ["primevideo.com", "apple.com", "bestellbestaetigung@amazon.de", "auto-confirm@amazon.de"]          # IMAP-Suche nach Absender (Teilstring)
EPISODE = re.compile(r"\b(?:Ep\.|Episode|Folge)\s*\d", re.I)     # Kauf einer einzelnen Folge
AUTO_ACCEPT = 0.9                                 # ab dieser Sicherheit ohne Rückfrage übernehmen


def normalize(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(the|der|die|das|a|an)\b", " ", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def score(query: str, year: int | None, cand: dict) -> float:
    q = normalize(clean_title(query))
    names = {normalize(cand.get("title") or ""), normalize(cand.get("original_title") or "")}
    if q in names:
        s = 0.92
    elif any(n and (n.startswith(q) or q.startswith(n)) for n in names):
        s = 0.6
    else:
        s = 0.35
    if year and cand.get("year"):
        s += 0.08 if abs(cand["year"] - year) <= 1 else -0.3
    return round(max(0.0, min(1.0, s)), 2)


async def itunes_year(store_id: str) -> int | None:
    """Erscheinungsjahr zur Apple-Store-ID (öffentliche iTunes-Lookup-API)."""
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get("https://itunes.apple.com/lookup", params={"id": store_id, "country": "de"})
            res = r.json().get("results") or []
            return int(res[0]["releaseDate"][:4]) if res and res[0].get("releaseDate") else None
    except (httpx.HTTPError, ValueError, KeyError):
        return None


class Importer:
    def __init__(self, db, get_tmdb, on_change=lambda: None, notify=None, settings=None):
        self.db, self.get_tmdb, self.on_change = db, get_tmdb, on_change
        self.notify = notify or (lambda title, msg: None)
        self.settings = settings
        self.lock = asyncio.Lock()

    # ---------- Belege verarbeiten ----------
    async def ingest(self, raw: bytes, source: str = "mail", mailbox: str = "") -> dict:
        mid, items = await asyncio.to_thread(parse_message, raw)     # CPU-Arbeit nicht im Event-Loop
        return await self._ingest_parsed(mid, items, source, mailbox)

    @staticmethod
    def read_mailbox_file(f) -> tuple[int, list[tuple[str | None, list[dict]]]]:
        """Exportierten Mailordner lesen: (Anzahl Mails, erkannte Belege). Andere Mails werden sofort verworfen."""
        count, found = 0, []
        for raw in read_mbox(f):
            count += 1
            if maybe_receipt(re.split(rb"\r?\n\r?\n", raw, maxsplit=1)[0] + b"\n\n"):
                mid, items = parse_message(raw)
                if items:
                    found.append((mid, items))
        return count, found

    async def ingest_many(self, parsed: list) -> dict:
        async with self.lock:
            total = {"new": 0, "imported": 0}
            for mid, items in parsed:
                try:
                    r = await self._ingest_parsed(mid, items, "upload", "")
                except Exception:  # noqa: BLE001 – ein kaputter Beleg darf den Rest nicht aufhalten
                    log.exception("Beleg aus Mailordner nicht übernommen")
                    continue
                total["new"] += r["new"]
                total["imported"] += r["imported"]
            self.on_change()
            return total

    async def _ingest_parsed(self, mid: str | None, items: list[dict], source: str, mailbox: str) -> dict:
        if mid and self.db.message_seen(mid):
            return {"skipped": 1, "new": 0, "imported": 0}
        stats = {"skipped": 0, "new": 0, "imported": 0}
        for item in items:
            source_key = item["disc"]["source"] if item.get("disc") else item["provider"]   # Discs: uhd/bluray/dvd
            if self.db.edition_exists(source_key, item.get("order_id"), item.get("store_id")):
                continue
            item.update(source=source, message_id=mid, disc=json.dumps(item["disc"]) if item.get("disc") else None)
            iid = self.db.add_import(item)
            if iid is None:
                continue
            stats["new"] += 1
            if await self.match(iid):
                stats["imported"] += 1
        if mid:
            self.db.mark_seen(mid, mailbox)
        return stats

    async def match(self, import_id: int) -> bool:
        """TMDB-Treffer suchen. Gibt True zurück, wenn die Position direkt übernommen wurde."""
        imp = self.db.get_import(import_id)
        tmdb = self.get_tmdb()
        if not imp or not tmdb:
            return False
        if imp["media"] == "tv":
            return await self._match_tv(imp)
        if is_box(imp["raw_title"]):
            self.db.update_import(import_id, note="Box mit mehreren Filmen – übernehmen und dann aufteilen")
            return False
        year = year_in_title(imp["raw_title"])
        if not year and imp["provider"] == "apple" and imp["store_id"]:
            year = await itunes_year(imp["store_id"])
        try:
            results = await tmdb.search(imp["raw_title"], year)
        except TMDBError as e:
            self.db.update_import(import_id, note=str(e))
            return False
        if not results:
            self.db.update_import(import_id, note="Kein TMDB-Treffer")
            return False
        scored = sorted(((score(imp["raw_title"], year, r), r) for r in results[:5]), key=lambda x: -x[0])
        conf, best = scored[0]
        if len(scored) > 1 and scored[1][0] >= conf and conf < 1:      # zwei gleich gute Treffer
            conf = min(conf, 0.7)
        self.db.update_import(import_id, tmdb_id=best["tmdb_id"], match_title=best["title"],
                              match_year=best.get("year"), match_poster=best.get("poster"), confidence=conf,
                              match_media="movie", note=None)
        if conf >= AUTO_ACCEPT and imp["kind"] in ("kauf", "leihe"):
            await self.accept(import_id, notify=True)
            return True
        return False

    async def _match_tv(self, imp: dict) -> bool:
        """Serienkauf (Staffel, Folge, Box): Serie auf TMDB suchen, Staffel aus dem Titel lesen."""
        tmdb = self.get_tmdb()
        try:
            results = await tmdb.search_tv(imp["raw_title"])
        except TMDBError as e:
            self.db.update_import(imp["id"], note=str(e))
            return False
        if not results:
            self.db.update_import(imp["id"], note="Keine Serie auf TMDB gefunden")
            return False
        query = tv_queries(imp["raw_title"])[0]
        scored = sorted(((score(query, None, r), r) for r in results[:5]), key=lambda x: -x[0])
        conf, best = scored[0]
        if len(scored) > 1 and scored[1][0] >= conf:
            conf = min(conf, 0.7)
        season = season_in_title(imp["raw_title"])
        self.db.update_import(imp["id"], tmdb_id=best["tmdb_id"], match_title=best["title"], match_year=best.get("year"),
                              match_poster=best.get("poster"), confidence=conf, match_media="tv",
                              note=f"Staffel {season}" if season and season != "komplett" else
                              ("Komplette Serie" if season else None))
        if conf >= AUTO_ACCEPT and imp["kind"] in ("kauf", "leihe"):
            await self.accept(imp["id"], notify=True)
            return True
        return False

    async def accept(self, import_id: int, kind: str | None = None, tmdb_id: int | None = None,
                     notify: bool = False, manual: bool = False, media: str | None = None) -> int | None:
        imp = self.db.get_import(import_id)
        if not imp or imp["status"] == "imported":
            return imp and imp["movie_id"]
        tmdb = self.get_tmdb()
        if tmdb_id and not media:
            media = "movie"                     # ausdrücklich gewählter Treffer ohne Angabe = Film
        media = media or imp.get("match_media") or ("tv" if imp["media"] == "tv" else "movie")
        tmdb_id = None if manual else (tmdb_id or imp["tmdb_id"])
        data = None
        if tmdb and tmdb_id:
            try:
                data = await tmdb.details(tmdb_id, media)
            except TMDBError:
                data = None
        if not data:
            data = {"tmdb_id": tmdb_id, "title": (None if manual else imp["match_title"]) or clean_title(imp["raw_title"]),
                    "year": (None if manual else imp["match_year"]) or year_in_title(imp["raw_title"]),
                    "media": media if tmdb_id else ("tv" if imp["media"] == "tv" else "movie")}
        movie_id = self.db.add_movie(data)
        kind = kind if kind in ("kauf", "leihe", "offen") else imp["kind"]
        disc = json.loads(imp["disc"]) if imp.get("disc") else None
        if imp["provider"] == "liste" and disc and any(
                e["source"] == disc["source"] for e in self.db.get_movie(movie_id)["editions"]):
            # Disc schon erfasst (z. B. aus einer Amazon-Bestellung) → keine doppelte Version
            self.db.update_import(import_id, status="imported", movie_id=movie_id, kind=kind, tmdb_id=tmdb_id,
                                  note="War schon in der Sammlung")
            self.on_change()
            return movie_id
        season = season_in_title(imp["raw_title"]) if data.get("media") == "tv" else None
        episode = bool(season and EPISODE.search(imp["raw_title"]))
        if imp["provider"] == "amazon" and not disc and self._fill_edition(movie_id, imp, kind, season, episode):
            self.db.update_import(import_id, status="imported", movie_id=movie_id, kind=kind, tmdb_id=tmdb_id,
                                  note="Zur vorhandenen Version ergänzt")
            self.on_change()
            return movie_id
        self.db.add_edition(movie_id, {
            "source": disc["source"] if disc else imp["provider"], "kind": kind,
            "video": disc["video"] if disc else None, "steelbook": disc["steelbook"] if disc else False, "price": imp["price"], "purchase_date": imp["purchase_date"],
            "order_id": imp["order_id"], "store_id": imp["store_id"], "cut": cut_in_title(imp["raw_title"]),
            "season": season,
            "note": imp["raw_title"] if not episode and normalize(imp["raw_title"]) != normalize(data["title"]) else None,
        })
        self.db.update_import(import_id, status="imported", movie_id=movie_id, kind=kind, tmdb_id=tmdb_id)
        self.on_change()
        if notify and kind == "kauf":
            src = {"uhd": "UHD Blu-ray", "bluray": "Blu-ray", "dvd": "DVD", "vhs": "VHS"}.get(disc["source"]) if disc else \
                {"apple": "Apple TV", "amazon": "Prime Video"}.get(imp["provider"], imp["provider"])
            label = "Neue Serie" if data.get("media") == "tv" else "Neuer Film"
            self.notify(f"{label} in Cinema OS", f"{data['title']} · {src}")
        return movie_id

    def _fill_edition(self, movie_id: int, imp: dict, kind: str, season: str | None, episode: bool) -> bool:
        """Prime-Beleg zu einer schon erfassten Version (z. B. aus einem Screenshot) ergänzen statt doppeln.
        Einzelfolgen sammeln sich in der Staffel, ihre Preise werden addiert."""
        movie = self.db.get_movie(movie_id)
        if movie.get("media") == "tv" and not season:       # Specials ohne Staffel nicht zusammenwerfen
            return False
        if not episode and imp["order_id"] and any(e["source"] == "amazon" and e["order_id"] == imp["order_id"]
                                                   for e in movie["editions"]):
            return True                                     # Beleg schon erfasst (z. B. per Datenexport)
        for e in movie["editions"]:
            if (e["source"], e["kind"], e["season"]) != ("amazon", kind, season) or (e["order_id"] and not episode):
                continue
            price = e["price"]
            if imp["price"] is not None and (episode or price is None):
                price = round((price or 0) + imp["price"], 2) if episode else imp["price"]
            self.db.update_edition(e["id"], {"price": price, "purchase_date": e["purchase_date"] or imp["purchase_date"],
                                             "order_id": e["order_id"] or imp["order_id"]})
            return True
        return False

    async def add_list(self, titles: list[str], source: str = "bluray") -> dict:
        """Titelliste (z. B. vom Regalfoto) als Disc-Käufe in die Prüfliste bzw. direkt in die Sammlung."""
        from .receipts import disc_format
        video = {"uhd": "4K", "bluray": "HD", "dvd": "SD", "vhs": "SD"}.get(source)
        stats = {"new": 0, "imported": 0, "skipped": 0}
        for raw in titles:
            fmt = disc_format(raw) or {"source": source, "video": video, "steelbook": False, "media": "movie"}
            iid = self.db.add_import({
                "provider": "liste", "order_id": "liste", "raw_title": raw, "title": raw, "kind": "kauf",
                "media": fmt["media"], "source": "liste", "disc": json.dumps(fmt)})
            if iid is None:
                stats["skipped"] += 1
                continue
            stats["new"] += 1
            if await self.match(iid):
                stats["imported"] += 1
        return stats

    def ignore(self, import_id: int) -> None:
        imp = self.db.get_import(import_id)
        if not imp or imp["status"] == "imported":   # Übernommenes nicht nachträglich verwerfen (sonst Doppelung)
            return
        self.db.update_import(import_id, status="ignored")
        self.on_change()

    # ---------- Postfächer ----------
    def _fetch(self, box: dict, since: str | None) -> list[bytes]:
        """Neue Belege eines Postfachs holen (blockierend, läuft im Thread)."""
        host, port = box["host"], int(box.get("port") or 993)
        # Zertifikat und Hostnamen prüfen – ohne Kontext prüft imaplib beides nicht.
        conn = imaplib.IMAP4_SSL(host, port, timeout=30, ssl_context=ssl.create_default_context())
        try:
            conn.login(box["username"], box["password"])
            folder = box.get("folder") or "INBOX"
            typ, _ = conn.select(f'"{folder}"', readonly=True)
            if typ != "OK":
                raise RuntimeError(f"Ordner „{folder}“ nicht gefunden")
            crit = []
            if since:
                d = date.fromisoformat(since)
                crit += ["SINCE", d.strftime("%d-%b-%Y")]
            uids = set()
            for sender in SENDERS:
                typ, data = conn.uid("SEARCH", None, *crit, "FROM", f'"{sender}"')
                if typ == "OK" and data and data[0]:
                    uids.update(data[0].split())
            out = []
            for uid in sorted(uids, key=int):
                typ, data = conn.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)])")
                head = data[0][1] if typ == "OK" and data and isinstance(data[0], tuple) else b""
                if head and not maybe_receipt(head):        # z. B. Sicherheitsmails von Apple: Text nie laden
                    continue
                header = head.decode(errors="ignore")
                m = re.search(r"^message-id:\s*(<[^>]+>)", header, re.I | re.M)
                if m and self.db.message_seen(m.group(1)):
                    continue
                typ, data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
                if typ == "OK" and data and isinstance(data[0], tuple):
                    out.append(data[0][1])
            return out
        finally:
            try:
                conn.logout()
            except Exception:  # noqa: BLE001
                pass

    async def sync(self, boxes: list[dict] | None = None) -> dict:
        """Gespeicherte Postfächer abrufen oder, mit `boxes`, einmalig ein nicht gespeichertes."""
        if self.lock.locked():
            return {"busy": True}
        async with self.lock:
            if boxes is None:
                boxes = [b for b in (self.settings.mailboxes if self.settings else []) if b.get("host")]
            total = {"new": 0, "imported": 0, "errors": []}
            for box in boxes:
                name = box.get("name") or box["username"]
                try:
                    raws = await asyncio.to_thread(self._fetch, box, self.settings.mail_since)
                    for raw in raws:
                        try:
                            r = await self.ingest(raw, "mail", name)
                        except Exception as e:  # noqa: BLE001 – eine kaputte Mail darf den Abruf nicht blockieren
                            log.exception("Postfach %s: Mail nicht lesbar", name)
                            total["errors"].append(f"{name}: Mail übersprungen ({e.__class__.__name__})")
                            self._mark_bad(raw, name)
                            continue
                        total["new"] += r["new"]
                        total["imported"] += r["imported"]
                    log.info("Postfach %s: %d neue Mails, %d Positionen, %d übernommen",
                             name, len(raws), total["new"], total["imported"])
                except (imaplib.IMAP4.error, OSError, RuntimeError, ValueError, ssl.SSLError) as e:
                    msg = str(e) or e.__class__.__name__
                    if isinstance(e, ssl.SSLCertVerificationError):
                        msg = f"Zertifikat des Mailservers ungültig ({e.verify_message or e})"
                    if "AUTHENTICATIONFAILED" in msg.upper() or "LOGIN" in msg.upper():
                        msg = "Anmeldung fehlgeschlagen. Benutzer, Passwort und IMAP-Freigabe prüfen."
                    total["errors"].append(f"{name}: {msg}")
                    log.warning("Postfach %s: %s", name, msg)
            self.db.meta_set("last_sync", datetime.now(timezone.utc).isoformat(timespec="seconds"))
            self.db.meta_set("last_sync_error", "; ".join(total["errors"]) or None)
            self.on_change()
            return total

    def _mark_bad(self, raw: bytes, mailbox: str) -> None:
        """Unlesbare Mail als gesehen merken, damit sie nicht bei jedem Abruf wieder alles anhält."""
        m = re.search(rb"^message-id:[ \t]*(<[^>\r\n]{1,500}>)", raw[:65536], re.I | re.M)
        if m:
            self.db.mark_seen(m.group(1).decode(errors="ignore"), mailbox)

    async def loop(self, interval_min: int):
        await asyncio.sleep(20)
        while True:
            try:
                await self.sync()
            except Exception:  # noqa: BLE001 – Schleife darf nie sterben
                log.exception("Import fehlgeschlagen")
            await asyncio.sleep(max(10, interval_min) * 60)


def ha_notifier():
    """Benachrichtigung in Home Assistant über die Supervisor-Core-API."""
    from .mqtt import supervisor_token

    def notify(title: str, message: str):
        token = supervisor_token()
        if not token:
            return
        try:
            httpx.post("http://supervisor/core/api/services/persistent_notification/create", timeout=5,
                       headers={"Authorization": f"Bearer {token}"},
                       json={"title": title, "message": message, "notification_id": f"cinema_os_{abs(hash(message))}"})
        except httpx.HTTPError as e:
            log.info("Benachrichtigung fehlgeschlagen: %s", e)
    return notify


__all__ = ["Importer", "ha_notifier", "poster_url", "os"]
