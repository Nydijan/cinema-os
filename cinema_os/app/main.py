"""Cinema OS – Web-App (FastAPI, servergerendert, läuft hinter HA Ingress)."""
import asyncio
import hashlib
import json
import re
from html import escape
import logging
import os
import random
from contextlib import asynccontextmanager
from urllib.parse import quote
from pathlib import Path

from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import __version__
from .config import DATA_DIR, load_settings
from .db import DIGITAL, KINDS, SOURCES, Database
from .receipts import MAX_MAIL_BYTES, is_mbox
from . import ha, omdb, player, scan, vorschlag
from .profiles import SICHT
from .wishes import FORMATS, released
from .importer import Importer, ha_notifier
from .kino import ACTIVE, Kino
from .mailboxes import MailboxError, MailboxStore, one_time
from .mqtt import Publisher
from .tmdb import TMDB, TMDBError, poster_url

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", force=True)
logging.getLogger("cinema_os").info("Cinema OS %s startet", __import__("app").__version__)
HERE = Path(__file__).parent

settings = load_settings()
db = Database(DATA_DIR / "cinema_os.db")
tmdb = TMDB(settings.tmdb_token, settings.language, settings.region) if settings.tmdb_enabled else None
mqtt = Publisher()
kino = Kino(db, mqtt.publish_kino)


def full_stats() -> dict:
    with db.as_profile():                   # Sensoren hängen nicht davon ab, wer gerade klickt
        s = db.stats()
    s["last_sync"] = db.meta_get("last_sync")
    s["sync_error"] = db.meta_get("last_sync_error")
    return s


def changed():
    db.settle_wishes()
    mqtt.publish(full_stats())
    try:                                    # neue Filme können zu einer Reihe gehören
        asyncio.get_running_loop().create_task(sync_reihen())
    except RuntimeError:
        pass


_reihen_busy = False
REIHE_FRESH = 30 * 86400


async def sync_reihen() -> None:
    """Ordnet Filme ihren TMDB-Reihen zu und lädt die Teile jeder Reihe (höchstens alle 30 Tage neu)."""
    global _reihen_busy
    if not tmdb or _reihen_busy:
        return
    from datetime import datetime, timezone
    log = logging.getLogger("cinema_os.reihen")
    _reihen_busy = True
    if True:
        try:
            for m in db.movies_without_collection_id():
                try:
                    cid, name = await tmdb.collection_of(m["tmdb_id"])
                except TMDBError as e:
                    log.info("Reihe für TMDB %s: %s", m["tmdb_id"], e)
                    continue
                db.set_collection(m["id"], cid, name)
                await asyncio.sleep(0.05)
            for cid, name in db.collection_ids():
                rid = db.ensure_tmdb_reihe(cid, name)
                r = db.reihe(rid)
                if r.get("fetched_at") and all("date" in p for p in r["parts"]):    # vor 0.9 ohne genaues Datum
                    age = datetime.now(timezone.utc) - datetime.fromisoformat(r["fetched_at"])
                    if age.total_seconds() < REIHE_FRESH:
                        continue
                try:
                    db.set_reihe_tmdb(rid, await tmdb.collection(cid))
                except TMDBError as e:
                    log.info("Reihe %s: %s", cid, e)
                await asyncio.sleep(0.05)
            for m in db.movies_without_keywords():
                try:
                    db.set_keywords(m["id"], await tmdb.keywords(m["tmdb_id"], m["media"]))
                except TMDBError as e:
                    log.info("Schlagwörter für TMDB %s: %s", m["tmdb_id"], e)
                await asyncio.sleep(0.05)
        except Exception:                      # Hintergrundaufgabe darf die App nie stören
            log.exception("Reihen-Abgleich fehlgeschlagen")
        finally:
            _reihen_busy = False


# Postfächer liegen im privaten Datenordner, nicht in der (für Admins lesbaren) Add-on-Konfiguration.
mailbox_store = MailboxStore(DATA_DIR / "mailboxes.json")
legacy_mailboxes = bool(settings.mailboxes)          # stehen noch Zugangsdaten in der HA-Konfiguration?
if mailbox_store.migrate(settings.mailboxes):
    logging.getLogger("cinema_os").info("Postfächer aus der App-Konfiguration übernommen")
settings.mailboxes = mailbox_store.load()


def known_mailboxes() -> set[str]:
    try:
        return set(json.loads(db.meta_get("mailbox_names") or "[]"))
    except (TypeError, ValueError):
        return set()


def remember_mailboxes(names: set[str]) -> None:
    db.meta_set("mailbox_names", json.dumps(sorted(names)))


def missing_mailboxes() -> list[str]:
    """Früher eingerichtete Postfächer ohne Zugangsdaten: Backups enthalten sie absichtlich nicht."""
    return sorted(known_mailboxes() - {b.get("name") or "" for b in mailbox_store.load()})


if settings.mailboxes:
    remember_mailboxes(known_mailboxes() | {b["name"] for b in settings.mailboxes if b.get("name")})

importer = Importer(db, lambda: tmdb, on_change=changed, notify=ha_notifier(), settings=settings)


@asynccontextmanager
async def lifespan(_app):
    mqtt.start(full_stats)
    # Standard: Abruf nur auf Knopfdruck. Ein Intervall > 0 in der Konfiguration schaltet den Takt ein.
    task = asyncio.create_task(importer.loop(settings.mail_interval)) if settings.mail_interval > 0 else None
    sync = asyncio.create_task(sync_reihen())
    kino.resume()
    yield
    await kino.shutdown()                        # Sitzung bleibt gespeichert und geht nach dem Neustart weiter
    sync.cancel()
    if task:
        task.cancel()
    mqtt.stop()


app = FastAPI(title="Cinema OS", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
              openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

# Nur der Ingress-Proxy des Supervisors darf die App erreichen. Andere Add-ons im hassio-Netz kämen
# sonst ohne Anmeldung an alle Routen. Für lokale Entwicklung: CINEMA_ALLOWED_PEERS="127.0.0.1".
MAX_RESTORE_BYTES = 50_000_000   # JSON-Sicherung der Sammlung
MAX_PHOTO_BYTES = 20_000_000     # Regalfoto
INGRESS_PEERS = {p.strip() for p in os.environ.get("CINEMA_ALLOWED_PEERS", "172.30.32.2").split(",") if p.strip()}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@app.middleware("http")
async def ingress_only(request: Request, call_next):
    peer = request.scope.get("client")
    if not peer or peer[0] not in INGRESS_PEERS:
        return Response("Nur über Home Assistant erreichbar.", status_code=403)
    # CSRF-Schutz: Browser melden bei Formularen von fremden Seiten Sec-Fetch-Site: cross-site.
    if request.method in UNSAFE_METHODS and request.headers.get("sec-fetch-site", "").lower() == "cross-site":
        return Response("Anfrage von fremder Seite abgelehnt.", status_code=403)
    if not request.url.path.startswith("/static/") and request.url.path != "/api/health":
        blocked = resolve_view(request)
        if blocked:
            return blocked
    return await call_next(request)


# ---------------- Profile: wer schaut gerade? ----------------
VIEW_COOKIE = "cinema_profil"


def _header(request: Request, name: str) -> str:
    raw = request.headers.get(name, "").strip()
    try:
        return raw.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return raw


def resolve_view(request: Request) -> Response | None:
    """Ordnet das Home-Assistant-Konto (vom Ingress mitgegeben) einem Profil zu und setzt die Sicht."""
    uid, acc = _header(request, "X-Remote-User-Id"), None
    if uid:
        acc = db.account(uid, [_header(request, "X-Remote-User-Display-Name"), _header(request, "X-Remote-User-Name")])
        if acc["mode"] == "gesperrt" or (acc["mode"] == "neu" and db.accounts_linked()):
            return templates.TemplateResponse(request, "locked.html", {"name": acc["name"], "base": base(request)},
                                              status_code=403)
    ids = [p["id"] for p in db.profiles()]
    own = acc["profile_id"] if acc and acc["mode"] == "profil" else None
    view = (own,) if own in ids else (ids[0],)
    # Der Umschalter gilt nur für das Konto, das ihn betätigt hat
    who, _, choice = request.cookies.get(VIEW_COOKIE, "").rpartition(":")
    if who == uid:
        if choice == "beide":
            view = tuple(ids)
        elif choice.isdigit() and int(choice) in ids:
            view = (int(choice),)
    request.state.uid, request.state.shared = uid, own is None
    SICHT.set(view)
    return None


templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals.update(SOURCES=SOURCES, KINDS=KINDS, version=__version__, poster=poster_url)
templates.env.filters["euro"] = lambda v: f"{v:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".") \
    if v is not None else "–"
templates.env.filters["datum"] = lambda d: ".".join(reversed(d[:10].split("-"))) if d else ""
from .tmdb import is_box as _is_box, season_in_title as _season_in_title


def _is_tv(title: str) -> bool:
    from .tmdb import TV_WORDS
    return bool(title and (TV_WORDS.search(title) or _season_in_title(title)))
templates.env.globals["is_box"] = _is_box
templates.env.globals["best_edition"] = player.best_edition
templates.env.globals["playable"] = player.playable
templates.env.filters["sterne"] = lambda n: f"{n / 2:.1f}".replace(".0", "").replace(".", ",")
templates.env.globals.update(FORMATS=FORMATS, erschienen=released)
templates.env.globals["heute"] = lambda: __import__("datetime").datetime.now(
    __import__("datetime").timezone.utc).date().isoformat()
templates.env.filters["fromjson"] = lambda s: json.loads(s) if s else None
templates.env.filters["zeit"] = lambda d: (__import__("datetime").datetime.fromisoformat(d).astimezone()
                                           .strftime("%d.%m.%Y %H:%M")) if d else "noch nie"
templates.env.filters["runtime"] = lambda m: f"{m // 60} Std. {m % 60} Min." if m else ""


def pick(tmdb_id, media: str = "") -> tuple[int | None, str]:
    """Treffer aus Formularen: '123' + media oder kombiniert 'tv:123'."""
    val = str(tmdb_id or "").strip()
    if ":" in val:
        media, val = val.split(":", 1)
    return (int(val) if val.isdigit() else None), ("tv" if media == "tv" else "movie")


def base(request: Request) -> str:
    """Ingress-Präfix, damit alle Links hinter /api/hassio_ingress/<token> funktionieren."""
    return request.headers.get("X-Ingress-Path", "").rstrip("/")


def render(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, {"base": base(request), "tmdb_on": bool(tmdb),
                                                      "pending_imports": db.import_counts().get("pending", 0),
                                                      "wunsch_ids": db.wish_ids(),
                                                      "nav_tags": db.tags(), **view_ctx(request), **ctx})


def view_ctx(request: Request) -> dict:
    people, view = db.profiles(), db.view()
    active = [p for p in people if p["id"] in view]
    q = request.url.query
    here = request.url.path + (f"?{q}" if q and "kategorie=" not in q else "")
    return dict(profile=people, sicht=active, beide=len(active) > 1, hier=here if request.method == "GET" else "/",
                sicht_name=active[0]["name"] if len(active) == 1 else ("Beide" if len(active) == 2 else "Alle"))


def go(request: Request, path: str):
    return RedirectResponse(base(request) + path, status_code=303)


# ---------------- Seiten ----------------
HOME_TAGS = 3   # so viele Kategorien zeigt Home (je eine Spalte)
HOME_FULL = "Auf Home passen höchstens 3 Kategorien – erst bei einer anderen das Häkchen entfernen."


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    galleries = []
    rank, home_tags = {}, []                                # bei „Beide“ abwechselnd aus beiden Profilen
    for t in (t for t in db.tags() if t["on_home"]):
        rank[t["profile_id"]] = rank.get(t["profile_id"], 0) + 1
        home_tags.append((rank[t["profile_id"]], t))
    for tag in [t for _, t in sorted(home_tags, key=lambda x: x[0])][:HOME_TAGS]:
        movies = db.list_movies(tag=tag["id"], sort="tagged", limit=300)
        galleries.append({"tag": tag, "all": movies,
                          "movies": random.sample(movies, min(6, len(movies)))})
    pool = [m for g in galleries for m in g["all"] if m.get("backdrop_path")]
    latest = db.list_movies(only_owned=True, limit=24)
    if pool:
        featured, eyebrow = random.choice(pool), "Aus deinen Lieblingsfilmen"
    else:
        featured = next((m for m in latest if m.get("backdrop_path")), latest[0] if latest else None)
        eyebrow = "Zuletzt hinzugefügt"
    zu_bewerten = 0 if len(db.view()) > 1 else db.next_to_rate(db.view()[0])[1]["offen"]
    return render(request, "home.html", zu_bewerten=zu_bewerten, stats=db.stats(), galleries=galleries, featured=featured,
                  eyebrow=eyebrow, has_movies=bool(latest), page="home")


@app.get("/kopf/{movie_id}", response_class=HTMLResponse)
async def hero_part(request: Request, movie_id: int):
    movie = db.get_movie(movie_id)
    if not movie:
        return HTMLResponse("", status_code=404)
    return render(request, "partials/hero.html", featured=movie, eyebrow="Ausgewählt")


def group_items(movies: list[dict]) -> list[dict]:
    """Fasst Filme derselben Reihe zu einer Kachel zusammen (ab 2 Treffern), an der Stelle des ersten."""
    groups = db.grouping()
    members: dict[int, list[dict]] = {}
    for m in movies:
        if m["id"] in groups:
            members.setdefault(groups[m["id"]]["id"], []).append(m)
    items, done = [], set()
    for m in movies:
        r = groups.get(m["id"])
        if r and len(members[r["id"]]) > 1:
            if r["id"] not in done:
                done.add(r["id"])
                ms = sorted(members[r["id"]], key=lambda x: (x.get("year") or 9999, x["title"]))
                total = len(r["parts"]) if r["kind"] == "tmdb" and r["parts"] else None
                items.append({"reihe": r, "members": ms, "total": total,
                              "owned": sum(1 for x in ms if x["besitz"])})
        else:
            items.append({"movie": m})
    return items


@app.get("/sammlung", response_class=HTMLResponse)
async def collection(request: Request, q: str = "", genre: str = "", source: str = "",
                     sort: str = "added", alle: int = 0, kategorie: str = "", art: str = "",
                     reihen: str = "", f: str = "", status: str = "", bild: str = ""):
    tag = int(kategorie) if kategorie.isdigit() else None
    art = art if art in ("movie", "tv") else ""
    # „Reihen zusammenfassen“ merkt sich die App; f=1 heißt: kommt aus dem Filterformular
    grouped = (reihen == "1") if (f or reihen) else request.cookies.get("cinema_reihen") == "1"
    movies = db.list_movies(q=q, genre=genre, source=source, sort=sort, only_owned=not alle and not tag, tag=tag,
                            media=art, status=status, bild=bild)
    ctx = dict(movies=movies, bild=bild, q=q, genre=genre, source=source, sort=sort, alle=alle, kategorie=tag, art=art, status=status,
               genres=db.genres(), tags=db.tags(), page="collection", grouped=grouped,
               items=group_items(movies) if grouped else [{"movie": m} for m in movies])
    if request.headers.get("HX-Request") and request.headers.get("HX-Target") == "grid":
        resp = render(request, "partials/grid.html", **ctx)
    else:
        resp = render(request, "collection.html", **ctx)
    resp.set_cookie("cinema_reihen", "1" if grouped else "0", max_age=365 * 86400, samesite="lax", httponly=True)
    return resp


@app.get("/film/{movie_id}", response_class=HTMLResponse)
async def movie_page(request: Request, movie_id: int):
    movie = db.get_movie(movie_id)
    if not movie:
        return go(request, "/sammlung")
    if settings.omdb_key and movie.get("tmdb_id") and omdb.stale(movie.get("omdb")):
        await refresh_omdb(movie)
    return render(request, "movie.html", m=movie, digital=DIGITAL, tags=db.tags(), page="collection",
                  **movie_reihen_ctx(movie))


def movie_reihen_ctx(movie: dict) -> dict:
    mine = set(db.universes_for_movie(movie["id"]))
    universes = [r for r in db.reihen() if r["kind"] == "eigen"]
    return dict(tmdb_reihe=db.reihe_for_movie(movie), universes=universes, in_universes=mine)


async def refresh_omdb(movie: dict) -> None:
    """Wertungen holen (höchstens alle 30 Tage, nach Fehlern frühestens am nächsten Tag)."""
    imdb_id = movie.get("imdb_id")
    if not imdb_id and tmdb:
        try:
            imdb_id = await tmdb.imdb_id(movie["tmdb_id"], movie.get("media", "movie"))
        except TMDBError:
            imdb_id = None
    if not imdb_id:
        data = {"fetched": __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
                .isoformat(timespec="seconds"), "error": "keine IMDb-ID"}
    else:
        data = await omdb.ratings(imdb_id, settings.omdb_key)
    db.set_omdb(movie["id"], imdb_id, data)
    movie["imdb_id"], movie["omdb"] = imdb_id or movie.get("imdb_id"), data


@app.get("/hinzufuegen", response_class=HTMLResponse)
async def add_page(request: Request, q: str = "", jahr: str = ""):
    results, error = [], None
    if q and tmdb:
        try:
            results = await tmdb.search(q, int(jahr) if jahr.isdigit() else None, tv=True)
            for r in results:
                r["owned_id"] = db.find_by_tmdb(r["tmdb_id"], r["media"])
                r["editions"] = db.get_movie(r["owned_id"])["editions"] if r["owned_id"] else []
        except TMDBError as e:
            error = str(e)
    ctx = dict(q=q, jahr=jahr, results=results, error=error, page="add")
    if request.headers.get("HX-Request"):
        return render(request, "partials/search_results.html", **ctx)
    return render(request, "add.html", **ctx)


async def ask_twice(request: Request, movie_id: int, twin: dict):
    """Gleiche Fassung schon da: nachfragen statt still ein zweites Exemplar anlegen."""
    form = await request.form()
    fields = [(k, v) for k, v in form.multi_items() if isinstance(v, str) and k != "trotzdem"]
    return render(request, "doppelt.html", m=db.get_movie(movie_id), twin=twin, fields=fields, ziel=request.url.path,
                  page="add")


@app.post("/hinzufuegen")
async def add_movie(request: Request, tmdb_id: str = Form(""), media: str = Form("movie"), title: str = Form(""),
                    year: str = Form(""), source: str = Form("apple"), kind: str = Form("kauf"),
                    price: str = Form(""), purchase_date: str = Form(""), video: str = Form(""),
                    season: str = Form(""), trotzdem: str = Form("")):
    tmdb_id, media = pick(tmdb_id, media)
    if not trotzdem:
        known = db.find_by_tmdb(tmdb_id, media) if tmdb_id else db.find_by_title({"title": title.strip(), "year": year if year.isdigit() else 0})
        neu = {"source": source, "kind": kind, "video": video, "season": season.strip() if media == "tv" else None}
        if twin := db.twin(known, neu):
            return await ask_twice(request, known, twin)
    if tmdb_id and tmdb:
        try:
            data = await tmdb.details(tmdb_id, media)
        except TMDBError:
            data = {"tmdb_id": tmdb_id, "title": title or f"TMDB {tmdb_id}", "media": media,
                    "year": int(year) if year.isdigit() else None}
    elif title.strip():
        data = {"title": title.strip(), "year": int(year) if year.isdigit() else None}
    else:
        return go(request, "/hinzufuegen")
    movie_id = db.add_movie(data)
    db.add_edition(movie_id, {
        "source": source if source in SOURCES else "other",
        "kind": kind if kind in KINDS else "kauf",
        "price": _price(price), "purchase_date": purchase_date, "video": video,
        "season": season.strip() if media == "tv" else None,
    })
    changed()
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/ausgabe")
async def add_edition(request: Request, movie_id: int, source: str = Form(...), kind: str = Form("kauf"),
                      price: str = Form(""), purchase_date: str = Form(""), video: str = Form(""),
                      hdr: str = Form(""), audio: str = Form(""), cut: str = Form(""),
                      steelbook: str = Form(""), deep_link: str = Form(""), note: str = Form(""),
                      trotzdem: str = Form(""), season: str = Form("")):
    season = season.strip()[:20]
    if not trotzdem and (twin := db.twin(movie_id, {"source": source, "kind": kind, "video": video, "cut": cut,
                                                    "steelbook": int(bool(steelbook)), "season": season or None})):
        return await ask_twice(request, movie_id, twin)
    if db.get_movie(movie_id):
        db.add_edition(movie_id, dict(source=source if source in SOURCES else "other",
                                      kind=kind if kind in KINDS else "kauf", price=_price(price), purchase_date=purchase_date,
                                      video=video, hdr=hdr, audio=audio, cut=cut, steelbook=bool(steelbook),
                                      deep_link=player.normalize_link(deep_link), note=note, season=season))
        changed()
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/ausgabe/{edition_id}")
async def update_edition(request: Request, movie_id: int, edition_id: int, source: str = Form(...),
                         kind: str = Form("kauf"), price: str = Form(""), purchase_date: str = Form(""),
                         video: str = Form(""), hdr: str = Form(""), audio: str = Form(""), cut: str = Form(""),
                         steelbook: str = Form(""), deep_link: str = Form(""), note: str = Form("")):
    season = (await request.form()).get("season")     # None = Feld nicht im Formular (Filme)
    movie = db.get_movie(movie_id)
    if movie and any(e["id"] == edition_id for e in movie["editions"]):
        extra = {"season": season.strip()[:20]} if season is not None and movie["media"] == "tv" else {}
        db.update_edition(edition_id, dict(
            **extra, source=source if source in SOURCES else "other", kind=kind if kind in KINDS else "kauf",
            price=_price(price), purchase_date=purchase_date, video=video, hdr=hdr, audio=audio, cut=cut,
            steelbook=bool(steelbook), deep_link=player.normalize_link(deep_link), note=note))
        changed()
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/ausgabe/{edition_id}/loeschen")
async def delete_edition(request: Request, movie_id: int, edition_id: int):
    movie = db.get_movie(movie_id)
    if movie and any(e["id"] == edition_id for e in movie["editions"]):   # nur Versionen dieses Films
        db.delete_edition(edition_id)
        changed()
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/gesehen")
async def toggle_watched(request: Request, movie_id: int, wann: str = Form("")):
    if wann == "heute":
        db.watched_today(movie_id)
    elif wann in ("plus", "minus"):
        db.count_view(movie_id, 1 if wann == "plus" else -1)
    else:
        db.toggle_watched(movie_id)
    changed()
    return go(request, f"/film/{movie_id}")


def _stars(v: str) -> int | None:
    return int(v) if v.isdigit() and 1 <= int(v) <= 10 else None


def _active(profil: int) -> bool:
    """Nur für Personen der aktuellen Sicht – ein altes Fenster darf nicht in ein anderes Profil schreiben."""
    return profil in db.view()


@app.post("/film/{movie_id}/sterne", response_class=HTMLResponse)
async def rate_movie(request: Request, movie_id: int, profil: int = Form(...), sterne: str = Form("")):
    movie = db.get_movie(movie_id)
    if not movie or not _active(profil):
        return HTMLResponse("Profil hat gewechselt. Bitte Seite neu laden.", status_code=409)
    before = next(p["stars"] for p in movie["personen"] if p["id"] == profil)
    value = _stars(sterne)
    db.set_stars(profil, movie_id, None if value == before else value)      # gleicher Stern noch einmal: entfernen
    changed()
    if request.headers.get("HX-Request"):
        return render(request, "partials/bewertung.html", m=db.get_movie(movie_id))
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/nicht-fuer-mich", response_class=HTMLResponse)
async def not_for_me(request: Request, movie_id: int, profil: int = Form(...)):
    movie = db.get_movie(movie_id)
    if not movie or not _active(profil):
        return HTMLResponse("Profil hat gewechselt. Bitte Seite neu laden.", status_code=409)
    before = next(p["not_for_me"] for p in movie["personen"] if p["id"] == profil)
    db.set_not_for_me(profil, movie_id, not before)
    if request.headers.get("HX-Request"):
        return render(request, "partials/bewertung.html", m=db.get_movie(movie_id))
    return go(request, f"/film/{movie_id}")


# ---------------- Sammlungscheck und Wunschliste ----------------
@app.get("/check", response_class=HTMLResponse)
async def check_page(request: Request):
    return render(request, "check.html", page="check", c=db.check(), doppelt=db.duplicates(), upgrades=db.upgrades(),
                  aus=db.dismissed())


@app.post("/check/ausblenden", response_class=HTMLResponse)
async def dismiss(request: Request, art: str = Form(...), ref: int = Form(...), titel: str = Form(""), zurueck: str = Form("")):
    db.dismiss(art, ref, titel, undo=bool(zurueck))
    if request.headers.get("HX-Request"):
        return HTMLResponse("")
    return go(request, "/check")


@app.get("/wunschliste", response_class=HTMLResponse)
async def wish_page(request: Request, meldung: str = ""):
    return render(request, "wunschliste.html", page="wish", offen=db.wishes(), erledigt=db.wishes(done=True), meldung=meldung)


@app.post("/wunschliste", response_class=HTMLResponse)
async def add_wish(request: Request, tmdb_id: int = Form(...), media: str = Form("movie"), titel: str = Form(""),
                   jahr: str = Form(""), poster: str = Form(""), format: str = Form("egal")):
    data = {"tmdb_id": tmdb_id, "media": media, "title": titel.strip()[:200] or f"TMDB {tmdb_id}",
            "year": int(jahr) if jahr.isdigit() else None,
            "poster_path": poster if poster.startswith("/") and len(poster) < 100 else None}
    status = db.add_wish(data, format)
    if request.headers.get("HX-Request"):
        if status == "vorhanden":
            return HTMLResponse('<span class="muted small">hast du schon</span>')
        return HTMLResponse(f'<a class="chip on" href="{escape(base(request))}/wunschliste">♥ Auf der Wunschliste</a>')
    return go(request, "/wunschliste" + ("?meldung=Diese Fassung hast du schon." if status == "vorhanden" else ""))


@app.post("/wunschliste/{wish_id}")
async def update_wish(request: Request, wish_id: int, format: str = Form(...)):
    ok = db.set_wish_format(wish_id, format)
    return go(request, "/wunschliste" + ("" if ok else "?meldung=Diese Fassung hast du schon."))


@app.post("/wunschliste/{wish_id}/loeschen")
async def delete_wish(request: Request, wish_id: int):
    db.delete_wish(wish_id)
    return go(request, "/wunschliste")


# ---------------- Was schauen wir heute? ----------------
@app.get("/heute", response_class=HTMLResponse)
async def tonight(request: Request):
    tags = db.tags()
    f = vorschlag.clean(dict(request.query_params), tags)
    skip = {int(x) for x in request.query_params.get("ohne", "").split(",")[:300] if x.isdigit()}
    pool = db.pool()
    res = vorschlag.suggest(pool, tags, f, skip)
    if res["treffer"] and not res["rest"]:                  # einmal durch: wieder von vorn
        skip = set()
        res = vorschlag.suggest(pool, tags, f)
    seen = sorted(skip | {x["m"]["id"] for x in res["filme"]})
    ctx = dict(f=f, res=res, ohne=",".join(map(str, seen)), tags=tags, moods=vorschlag.MOODS, page="heute")
    return render(request, "partials/heute_liste.html" if request.headers.get("HX-Request") else "heute.html", **ctx)


# ---------------- Schnellbewertung ----------------
def _rate_ctx(profil: int, movie_id: int | None = None, last: int | None = None) -> dict:
    nxt, counts = db.next_to_rate(profil)
    movie = db.get_movie(movie_id or nxt) if (movie_id or nxt) else None
    return dict(m=movie, counts=counts, person=next(p for p in db.profiles() if p["id"] == profil),
                last=db.get_movie(last) if last else None)


@app.get("/bewerten", response_class=HTMLResponse)
async def rate_page(request: Request):
    view = db.view()
    ctx = _rate_ctx(view[0]) if len(view) == 1 else {}
    return render(request, "rate.html", page="rate", **ctx)


@app.post("/bewerten/{movie_id}", response_class=HTMLResponse)
async def rate_step(request: Request, movie_id: int, profil: int = Form(...), wert: str = Form(...)):
    if db.view() != (profil,) or not db.get_movie(movie_id):
        return HTMLResponse("Profil hat gewechselt. Bitte Seite neu laden.", status_code=409)
    if wert == "zurueck":
        db.set_stars(profil, movie_id, None)
        db.set_skipped(profil, movie_id, None)
        db.set_not_for_me(profil, movie_id, False)
        return render(request, "partials/rate_card.html", **_rate_ctx(profil, movie_id))
    if _stars(wert):
        db.set_stars(profil, movie_id, _stars(wert))
    elif wert in ("ungesehen", "unklar"):
        db.set_skipped(profil, movie_id, wert)
    elif wert == "nicht":
        db.set_not_for_me(profil, movie_id, True)
    mqtt.publish(full_stats())
    return render(request, "partials/rate_card.html", was=wert, **_rate_ctx(profil, last=movie_id))


# ---------------- Profile verwalten ----------------
@app.post("/profil/wechseln")
async def switch_profile(request: Request, sicht: str = Form(...), zurueck: str = Form("/")):
    if not zurueck.startswith("/") or zurueck.startswith("//") or "\\" in zurueck:
        zurueck = "/"
    resp = go(request, zurueck)
    if sicht == "beide" or (sicht.isdigit() and int(sicht) in [p["id"] for p in db.profiles()]):
        # Eigenes Konto: nach dem Filmabend wieder das eigene Profil. Gemeinsames Gerät: Auswahl bleibt.
        resp.set_cookie(VIEW_COOKIE, f"{request.state.uid}:{sicht}", samesite="lax", httponly=True,
                        max_age=365 * 86400 if request.state.shared else 12 * 3600)
    return resp


@app.post("/profile")
async def add_profile(request: Request, name: str = Form(...), color: str = Form("")):
    ok = db.add_profile(name, color or None)
    return go(request, "/einstellungen" + ("" if ok else "?meldung=Name fehlt oder ist schon vergeben.") + "#profile")


@app.post("/profile/{profile_id}")
async def update_profile(request: Request, profile_id: int, name: str = Form(...), color: str = Form("")):
    ok = db.update_profile(profile_id, name, color)
    return go(request, "/einstellungen" + ("" if ok else "?meldung=Name fehlt oder ist schon vergeben.") + "#profile")


@app.post("/profile/{profile_id}/loeschen")
async def delete_profile(request: Request, profile_id: int):
    ok = db.delete_profile(profile_id)
    return go(request, "/einstellungen" + ("" if ok else "?meldung=Das letzte Profil bleibt.") + "#profile")


@app.post("/konten")
async def set_account(request: Request, user_id: str = Form(...), zuordnung: str = Form(...)):
    me = request.state.uid
    if user_id == me and zuordnung == "gesperrt":
        return go(request, "/einstellungen?meldung=Das eigene Konto lässt sich nicht sperren.#profile")
    if me and user_id != me:
        # Nicht aussperren: Sobald ein Konto verbunden ist, brauchen neue Konten eine Freigabe
        mine = next((a for a in db.accounts() if a["user_id"] == me), None)
        if mine and mine["mode"] == "neu":
            db.set_account(me, "geteilt")
    db.set_account(user_id, zuordnung)
    return go(request, "/einstellungen#profile")


@app.post("/film/{movie_id}/loeschen")
async def delete_movie(request: Request, movie_id: int):
    db.delete_movie(movie_id)
    changed()
    return go(request, "/sammlung")


@app.post("/film/{movie_id}/kategorie/{tag_id}")
async def toggle_tag(request: Request, movie_id: int, tag_id: int):
    if any(x["id"] == tag_id for x in db.tags()):          # nur eigene Kategorien
        db.toggle_tag(movie_id, tag_id)
    if request.headers.get("HX-Request"):
        return render(request, "partials/movie_tags.html", m=db.get_movie(movie_id), tags=db.tags())
    return go(request, f"/film/{movie_id}")


@app.post("/kategorien")
async def add_tag(request: Request, name: str = Form(...), color: str = Form(""), on_home: str = Form(""),
                  profil: str = Form("")):
    pid = int(profil) if profil.isdigit() and int(profil) in db.view() else db.view()[0]
    full = bool(on_home) and sum(1 for x in db.tags() if x["on_home"] and x["profile_id"] == pid) >= HOME_TAGS
    db.add_tag(name, color or None, bool(on_home) and not full, pid)
    return go(request, "/einstellungen?meldung=" + HOME_FULL + "#kategorien" if full else "/einstellungen#kategorien")


@app.post("/kategorien/{tag_id}")
async def update_tag(request: Request, tag_id: int, name: str = Form(...), color: str = Form("#e8b04a"),
                     on_home: str = Form("")):
    owner = next((x["profile_id"] for x in db.tags() if x["id"] == tag_id), None)
    if owner is None:                                      # gehört zu einem anderen Profil
        return go(request, "/einstellungen#kategorien")
    others = sum(1 for x in db.tags() if x["on_home"] and x["id"] != tag_id and x["profile_id"] == owner)
    full = bool(on_home) and others >= HOME_TAGS
    db.update_tag(tag_id, name, color, bool(on_home) and not full)
    return go(request, "/einstellungen?meldung=" + HOME_FULL + "#kategorien" if full else "/einstellungen#kategorien")


@app.post("/kategorien/{tag_id}/loeschen")
async def delete_tag(request: Request, tag_id: int):
    if any(x["id"] == tag_id for x in db.tags()):
        db.delete_tag(tag_id)
    return go(request, "/einstellungen#kategorien")


def ai_task_entity() -> str:
    return db.meta_get("ai_task") or ""


@app.get("/einstellungen", response_class=HTMLResponse)
async def settings_page(request: Request, importiert: int | None = None, meldung: str = "", postfach: str = ""):
    cfg = await player.suggest(player.load(db))
    ents, ha_error = {"media_player": [], "remote": [], "scene": [], "ai_task": [], "light": []}, None
    sources = {}
    try:
        for s in await ha.states():
            dom = s["entity_id"].split(".", 1)[0]
            if dom == "script":
                dom = "scene"
            if dom in ents:
                ents[dom].append((s["entity_id"], s["attributes"].get("friendly_name") or s["entity_id"]))
            if dom == "media_player":
                sources[s["entity_id"]] = s["attributes"].get("source_list") or []
    except ha.HAError as e:
        ha_error = str(e)
    for v in ents.values():
        v.sort(key=lambda x: x[1].lower())
    ai = ai_task_entity() or next((e for e, _ in ents["ai_task"] if "claude" in e), "") or \
        (ents["ai_task"][0][0] if ents["ai_task"] else "")
    return render(request, "settings.html", konten=db.accounts(), ich=request.state.uid, stats=db.stats(), mqtt_on=mqtt.ready.is_set(), tags=db.tags(),
                  mailboxes=mailbox_store.public(), legacy_mailboxes=legacy_mailboxes, missing_mailboxes=missing_mailboxes(),
                  mail_interval=settings.mail_interval, last_sync=db.meta_get("last_sync"), importiert=importiert,
                  postfach=postfach,
                  player=cfg, ents=ents, avr_sources=sources.get(cfg["avr"], []), ha_error=ha_error, ai_task=ai,
                  ean_key=bool(settings.ean_search_token), omdb_key=bool(settings.omdb_key), meldung=meldung, page="settings")


@app.post("/einstellungen/wiedergabe")
async def settings_player(request: Request):
    form = await request.form()
    data = dict(form)
    if "kino_form" in form:
        data["kino_aus"] = ",".join(dict.fromkeys(e for e in form.getlist("kino_aus") if str(e).startswith("light.")))
    player.save(db, data)
    if "ai_task" in form:
        db.meta_set("ai_task", form.get("ai_task") or "")
    return go(request, "/einstellungen?meldung=Gespeichert#wiedergabe")


@app.post("/postfaecher")
async def save_mailbox(request: Request, name: str = Form(""), host: str = Form(...), port: str = Form("993"),
                       username: str = Form(...), password: str = Form(""), folder: str = Form("INBOX")):
    try:
        settings.mailboxes = mailbox_store.save(name, host, port, username, password, folder)
        remember_mailboxes(known_mailboxes() | {b["name"] for b in settings.mailboxes})
    except MailboxError as e:
        return go(request, "/einstellungen?postfach=" + quote(str(e)) + "#postfaecher")
    return go(request, "/einstellungen?postfach=gespeichert#postfaecher")


@app.post("/postfaecher/loeschen")
async def delete_mailbox(request: Request, name: str = Form(...)):
    settings.mailboxes = mailbox_store.remove(name)
    remember_mailboxes(known_mailboxes() - {name})
    return go(request, "/einstellungen?postfach=entfernt#postfaecher")


@app.post("/postfaecher/vergessen")
async def forget_missing_mailboxes(request: Request):
    remember_mailboxes({b["name"] for b in mailbox_store.load() if b.get("name")})
    return go(request, "/einstellungen#postfaecher")


@app.get("/einstellungen/linktest", response_class=HTMLResponse)
async def link_test(request: Request, q: str = "", quelle: str = "apple"):
    import httpx
    from .linkfinder import find
    report, found = [], None
    q = q.strip()[:120]
    quelle = quelle if quelle in ("apple", "amazon") else "apple"
    movie = None
    if q:
        hits = db.list_movies(q=q, only_owned=False, limit=1)
        movie = db.get_movie(hits[0]["id"]) if hits else None
        titles = [movie["title"], movie.get("original_title")] if movie else [q]
        async with httpx.AsyncClient(timeout=10) as client:
            found = await find(quelle, titles, movie and movie.get("year"), movie and movie.get("tmdb_id"),
                               client, report, media=(movie or {}).get("media", "movie"))
    return render(request, "partials/linktest.html", q=q, quelle=quelle, report=report, found=found, movie=movie)


# ---------------- Abspielen ----------------
def toast(msg: str, ok: bool = True) -> HTMLResponse:
    return HTMLResponse(f'<div class="toast {"ok" if ok else "err"}" role="status">{escape(msg)}</div>',
                        headers={"HX-Trigger": "kino"})


# ---------------- Cinema Mode ----------------
@app.get("/kino", response_class=HTMLResponse)
async def kino_bar(request: Request):
    s = kino.visible()
    movie = db.get_movie(s["film"]) if s else None
    return render(request, "partials/kino.html", k=s if movie else None, aktiv=kino.active(), m=movie)


@app.post("/kino/{aktion}", response_class=HTMLResponse)
async def kino_action(request: Request, aktion: str):
    if aktion == "ende":
        await kino.stop()
    elif aktion in ("laeuft", "pause"):
        await (kino.manual(aktion) if (kino.s or {}).get("disc") else kino.toggle(aktion))
    elif aktion in ("gesehen", "weg") and not kino.active():
        if aktion == "gesehen" and kino.visible():
            db.watched_today(kino.s["film"])
            changed()
        kino.dismiss()
    return await kino_bar(request)


@app.post("/ausgabe/{edition_id}/abspielen", response_class=HTMLResponse)
async def play_edition(edition_id: int):
    movie_id = db.edition_movie(edition_id)
    movie = db.get_movie(movie_id) if movie_id else None
    edition = next((e for e in (movie or {}).get("editions", []) if e["id"] == edition_id), None)
    if not edition:
        return toast("Version nicht gefunden.", False)
    try:
        return toast(await player.start(db, movie, edition, kino))
    except ha.HAError as e:
        return toast(str(e), False)


@app.post("/film/{movie_id}/abspielen", response_class=HTMLResponse)
async def play_movie(movie_id: int):
    movie = db.get_movie(movie_id)
    edition = player.best_edition(movie) if movie else None
    if not edition:
        return toast("Keine abspielbare Version (Leihfilme sind ausgenommen).", False)
    try:
        return toast(await player.start(db, movie, edition, kino))
    except ha.HAError as e:
        return toast(str(e), False)


# ---------------- Scannen ----------------
@app.get("/scannen", response_class=HTMLResponse)
async def scan_page(request: Request):
    return render(request, "scan.html", page="scan")


@app.get("/scannen/ergebnis", response_class=HTMLResponse)
async def scan_result(request: Request, ean: str = "", q: str = ""):
    code = scan.valid_ean(ean)
    if not code:
        return render(request, "partials/scan_result.html", error="Kein gültiger Barcode (EAN-13 / UPC).", ean=ean)
    known = db.find_ean(code)
    if known and not q:
        return render(request, "partials/scan_result.html", known=known, ean=code)
    product = None if q else await scan.lookup(code, settings.ean_search_token)
    raw = (product or {}).get("title") or ""
    fmt = scan.guess_format(raw) if raw else {"source": "bluray", "video": "HD", "steelbook": False, "media": "movie"}
    query = q or (scan.product_query(raw) if raw else "")
    results, error = [], None
    if query and tmdb:
        try:
            results = (await tmdb.search(query, tv=bool(fmt.get("media") == "tv" or _is_tv(raw))))[:6]
            for r in results:
                owned = db.find_by_tmdb(r["tmdb_id"], r.get("media") or "movie")
                r["editions"] = db.get_movie(owned)["editions"] if owned else []
        except TMDBError as e:
            error = str(e)
    return render(request, "partials/scan_result.html", ean=code, product=product, raw=raw, fmt=fmt, q=query,
                  results=results, error=error, box=_is_box(raw), SOURCES=SOURCES)


@app.post("/scannen/speichern", response_class=HTMLResponse)
async def scan_save(request: Request, ean: str = Form(...), tmdb_id: str = Form(""), source: str = Form("bluray"),
                    raw: str = Form(""), steelbook: str = Form(""), box: str = Form(""), trotzdem: str = Form("")):
    code = scan.valid_ean(ean)
    if not code:
        return toast("Ungültiger Barcode.", False)
    source = source if source in ("uhd", "bluray", "dvd", "vhs", "other") else "bluray"
    edition = {"source": source, "kind": "kauf", "video": {"uhd": "4K", "bluray": "HD", "dvd": "SD", "vhs": "SD"}.get(source),
               "steelbook": bool(steelbook), "ean": code, "note": raw or None,
               "cut": __import__("app.tmdb", fromlist=["cut_in_title"]).cut_in_title(raw)}
    if box:
        movie_id = db.add_movie({"title": raw or f"Box {code}"})
        db.add_edition(movie_id, edition)
        changed()
        resp = HTMLResponse("")
        resp.headers["HX-Redirect"] = f"{base(request)}/film/{movie_id}/aufteilen"
        return resp
    tmdb_id, media = pick(tmdb_id)
    if not tmdb_id or not tmdb:
        return toast("Bitte einen Film auswählen.", False)
    if not trotzdem:
        known = db.find_by_tmdb(tmdb_id, media)
        twin = db.twin(known, edition) if media == "movie" else None      # Staffeln lassen sich am Barcode nicht prüfen
        if twin:
            fields = {"ean": code, "tmdb_id": f"{media}:{tmdb_id}", "source": source, "raw": raw, "steelbook": steelbook}
            return render(request, "partials/scan_doppelt.html", m=db.get_movie(known), twin=twin, fields=fields.items())
    try:
        data = await tmdb.details(tmdb_id, media)
    except TMDBError as e:
        return toast(str(e), False)
    movie_id = db.add_movie(data)
    if media == "tv":
        from .tmdb import season_in_title
        edition["season"] = season_in_title(raw)
    db.add_edition(movie_id, edition)
    changed()
    return render(request, "partials/scan_saved.html", title=data["title"], movie_id=movie_id,
                  src=SOURCES.get(source, source))


# ---------------- Liste & Regalfoto ----------------
@app.get("/import/liste", response_class=HTMLResponse)
async def list_page(request: Request):
    return render(request, "list_import.html", text="", ai=ai_task_entity() or True, page="import")


@app.post("/import/foto", response_class=HTMLResponse)
async def list_photo(request: Request, files: list[UploadFile]):
    titles, errors = [], []
    ent = ai_task_entity()
    if not ent:
        try:
            ent = next((s["entity_id"] for s in await ha.states() if s["entity_id"].startswith("ai_task.")), "")
        except ha.HAError:
            ent = ""
    for f in files[:6]:
        data = await f.read(MAX_PHOTO_BYTES + 1)
        if len(data) > MAX_PHOTO_BYTES:
            errors.append(f"{f.filename}: Foto größer als 20 MB")
            continue
        try:
            for t_ in await scan.read_shelf(data, f.filename or "foto.jpg", ent):
                if t_ not in titles:
                    titles.append(t_)
        except ha.HAError as e:
            errors.append(str(e))
    return render(request, "list_import.html", text="\n".join(titles), found=len(titles),
                  error="; ".join(dict.fromkeys(errors)) or None, ai=ent or True, page="import")


@app.post("/import/liste")
async def list_save(request: Request, text: str = Form(""), source: str = Form("bluray")):
    titles = scan.parse_list(text[:60_000])[:400]
    source = source if source in ("uhd", "bluray", "dvd", "vhs") else "bluray"
    r = await importer.add_list(titles, source)
    changed()
    msg = f"{r['new']} Titel eingelesen, {r['imported']} direkt übernommen"
    if r["skipped"]:
        msg += f", {r['skipped']} schon bekannt"
    return go(request, "/import?meldung=" + msg)


@app.get("/film/{movie_id}/zuordnen", response_class=HTMLResponse)
async def relink_search(request: Request, movie_id: int, q: str = ""):
    movie = db.get_movie(movie_id)
    if not movie:
        return go(request, "/sammlung")
    from .tmdb import clean_title
    q = q or clean_title(movie["title"])
    results, error = [], None
    if tmdb:
        try:
            results = await tmdb.search(q, tv=True)
        except TMDBError as e:
            error = str(e)
    else:
        error = "Kein TMDB-Token hinterlegt."
    return render(request, "relink.html", m=movie, q=q, results=results, error=error, page="collection")


@app.post("/film/{movie_id}/zuordnen")
async def relink_save(request: Request, movie_id: int, tmdb_id: str = Form(...), media: str = Form("movie")):
    tmdb_id, media = pick(tmdb_id, media)
    if not tmdb or not tmdb_id or not db.get_movie(movie_id):
        return go(request, f"/film/{movie_id}")
    try:
        data = await tmdb.details(tmdb_id, media)
    except TMDBError:
        return go(request, f"/film/{movie_id}/zuordnen")
    from .tmdb import cut_in_title
    from .tmdb import season_in_title
    for e in db.get_movie(movie_id)["editions"]:
        upd = {}
        if not e["cut"] and cut_in_title(e["note"] or ""):
            upd["cut"] = cut_in_title(e["note"] or "")
        if media == "tv" and not e.get("season") and season_in_title(e["note"] or ""):
            upd["season"] = season_in_title(e["note"] or "")
        if upd:
            db.update_edition(e["id"], upd)
    target = db.relink_movie(movie_id, data)
    changed()
    return go(request, f"/film/{target}")


@app.get("/film/{movie_id}/aufteilen", response_class=HTMLResponse)
async def split_page(request: Request, movie_id: int, q: str = "", reihe: int | None = None):
    movie = db.get_movie(movie_id)
    if not movie:
        return go(request, "/sammlung")
    from .tmdb import box_query
    q = q or box_query(movie["title"])
    collections, parts, coll, movies, error = [], [], None, [], None
    if not tmdb:
        error = "Kein TMDB-Token hinterlegt."
    else:
        try:
            collections = await tmdb.search_collections(q)
            if reihe is None and collections:
                reihe = collections[0]["id"]
            if reihe:
                coll = await tmdb.collection(reihe)
                parts = coll["parts"]
            movies = await tmdb.search(q)
        except TMDBError as e:
            error = str(e)
    known = {p["tmdb_id"] for p in parts}
    movies = [r for r in movies if r["tmdb_id"] not in known]
    return render(request, "split.html", m=movie, q=q, collections=collections, coll=coll, reihe=reihe,
                  parts=parts, movies=movies, error=error, page="collection")


@app.post("/film/{movie_id}/aufteilen")
async def split_save(request: Request, movie_id: int):
    movie = db.get_movie(movie_id)
    form = await request.form()
    ids = list(dict.fromkeys(int(i) for i in form.getlist("tmdb_id") if str(i).isdigit()))
    if not movie or not tmdb or not ids:
        return go(request, f"/film/{movie_id}/aufteilen")
    box = form.get("box_name") or movie["title"]
    created = []
    for tid in ids:
        try:
            data = await tmdb.details(tid)
        except TMDBError:
            continue
        new_id = db.add_movie(data)
        created.append(new_id)
        for tag_id in movie["tag_ids"]:
            if tag_id not in db.get_movie(new_id)["tag_ids"]:
                db.toggle_tag(new_id, tag_id)
        with db.conn() as c:                               # Sterne galten der Box, nicht den einzelnen Filmen
            for p in movie["personen"]:
                if p["watched"]:
                    db._merge(c, {"profile_id": p["id"], "movie_id": new_id, "watched": 1})
        for e in movie["editions"]:
            ed = {k: e[k] for k in ("source", "kind", "purchase_date", "order_id", "store_id", "video", "hdr",
                                    "audio", "cut", "steelbook", "deep_link")}
            ed["price"] = round(e["price"] / len(ids), 2) if e["price"] is not None else None
            ed["note"] = f"Teil von „{box}“"
            db.add_edition(new_id, ed)
    if created:
        db.delete_movie(movie_id)
    changed()
    if len(created) == 1:
        return go(request, f"/film/{created[0]}")
    from urllib.parse import quote
    from .tmdb import box_query
    return go(request, "/sammlung?q=" + quote(box_query(box)))


# ---------------- Import ----------------
@app.get("/import", response_class=HTMLResponse)
async def import_page(request: Request, meldung: str = ""):
    return render(request, "import.html", items=db.list_imports("pending"), counts=db.import_counts(),
                  recent=db.list_imports("imported", limit=15), mailboxes=mailbox_store.public(),
                  missing_mailboxes=missing_mailboxes(),
                  last_sync=db.meta_get("last_sync"), sync_error=db.meta_get("last_sync_error"),
                  busy=importer.lock.locked(), meldung=meldung, page="import")


@app.post("/import/abrufen")
async def import_sync(request: Request):
    if not settings.mailboxes:
        return go(request, "/import?meldung=" + "Kein Postfach eingerichtet")
    asyncio.create_task(importer.sync())
    await asyncio.sleep(1.5)
    return go(request, "/import?meldung=Abruf gestartet")


@app.post("/import/einmal")
async def import_once(request: Request, host: str = Form(...), port: str = Form("993"), username: str = Form(...),
                      password: str = Form(""), folder: str = Form("INBOX")):
    """Einmaliger Abruf: Die Zugangsdaten bleiben im Arbeitsspeicher und werden nirgends abgelegt."""
    try:
        box = one_time(host, port, username, password, folder)
    except MailboxError as e:
        return go(request, "/import?meldung=" + quote(str(e)))
    if importer.lock.locked():
        return go(request, "/import?meldung=Es läuft schon ein Import. Bitte danach noch einmal versuchen.")
    asyncio.create_task(importer.sync([box]))
    await asyncio.sleep(1.5)
    return go(request, "/import?meldung=Einmaliger Abruf gestartet. Die Zugangsdaten werden nicht gespeichert.")


@app.post("/import/dateien")
async def import_files(request: Request, files: list[UploadFile]):
    new = imported = 0
    mails, belege = 0, []
    for f in files[:500]:
        start = await f.read(5)
        await f.seek(0)
        if is_mbox(f.filename or "", start):
            n, found = await asyncio.to_thread(importer.read_mailbox_file, f.file)
            mails += n
            belege += found
            continue
        # Über der Grenze liest der Parser die Mail ohnehin nicht; mehr als nötig nicht einlesen.
        r = await importer.ingest(await f.read(MAX_MAIL_BYTES + 1), source="upload")
        new += r["new"]
        imported += r["imported"]
    if belege:
        task = asyncio.create_task(importer.ingest_many(belege))
        done, _ = await asyncio.wait({task}, timeout=15)
        if not done:                                          # große Ordner laufen im Hintergrund weiter
            return go(request, f"/import?meldung={len(belege)} Belege in {mails} Mails gefunden. "
                               "Sie werden im Hintergrund eingelesen.")
        r = task.result()
        new += r["new"]
        imported += r["imported"]
    changed()
    prefix = f"{len(belege)} Belege in {mails} Mails gefunden: " if mails else ""
    return go(request, f"/import?meldung={prefix}{new} neue Positionen, {imported} direkt übernommen")


@app.post("/import/sammel")
async def import_bulk(request: Request):
    form = await request.form()
    ids = [int(i) for i in form.getlist("id") if str(i).isdigit()]
    action = form.get("aktion", "")
    done = skipped = 0
    for iid in ids:
        if action == "ignorieren":
            importer.ignore(iid)
        elif action in ("kauf", "leihe"):
            imp = db.get_import(iid)
            if not imp or not imp["tmdb_id"]:          # ohne Treffer nichts raten
                skipped += 1
                continue
            await importer.accept(iid, kind=action)
        elif action == "neu_suchen":
            await importer.match(iid)
        done += 1
    changed()
    msg = f"{done} Positionen bearbeitet"
    if skipped:
        msg += f", {skipped} ohne Treffer übersprungen – bitte über „Suchen“ zuordnen"
    return go(request, "/import?meldung=" + msg)


@app.get("/import/{import_id}/suche", response_class=HTMLResponse)
async def import_search(request: Request, import_id: int, q: str = ""):
    imp = db.get_import(import_id)
    if not imp:
        return go(request, "/import")
    from .tmdb import clean_title
    q = q or clean_title(imp["raw_title"])
    results, error = [], None
    if tmdb:
        try:
            results = await tmdb.search(q, tv=True)
        except TMDBError as e:
            error = str(e)
    return render(request, "import_search.html", imp=imp, q=q, results=results, error=error, page="import")


@app.post("/import/{import_id}/uebernehmen")
async def import_accept(request: Request, import_id: int, kind: str = Form(""), tmdb_id: str = Form(""),
                        media: str = Form("")):
    picked, media = pick(tmdb_id, media)
    movie_id = await importer.accept(import_id, kind=kind or None, tmdb_id=picked, media=media if picked else None)
    tmdb_id = picked
    changed()
    if request.headers.get("HX-Request"):
        return HTMLResponse("")
    return go(request, f"/film/{movie_id}" if tmdb_id and movie_id else "/import")


@app.post("/import/{import_id}/box")
async def import_box(request: Request, import_id: int, kind: str = Form("kauf")):
    movie_id = await importer.accept(import_id, kind=kind, manual=True)
    changed()
    return go(request, f"/film/{movie_id}/aufteilen" if movie_id else "/import")


@app.post("/import/{import_id}/ignorieren")
async def import_ignore(request: Request, import_id: int):
    importer.ignore(import_id)
    if request.headers.get("HX-Request"):
        return HTMLResponse("")
    return go(request, "/import")


# ---------------- Reihen & Universen ----------------
COVER_DIR = DATA_DIR / "covers"
MAX_COVER_BYTES = 10_000_000
COVER_TYPES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


def _image_ext(raw: bytes) -> str | None:
    if raw[:3] == b"\xff\xd8\xff":
        return "jpg"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    return None


@app.get("/reihen", response_class=HTMLResponse)
async def reihen_page(request: Request, fehler: str = ""):
    alle = db.reihen()
    return render(request, "reihen.html", eigene=[r for r in alle if r["kind"] == "eigen"],
                  auto=[r for r in alle if r["kind"] == "tmdb"], fehler=fehler, page="reihen")


@app.post("/reihen")
async def reihe_create(request: Request, name: str = Form(""), movie_id: str = Form("")):
    rid = db.add_reihe(name)
    if not rid:
        return go(request, "/reihen")
    if movie_id.isdigit():
        db.add_to_reihe(rid, [int(movie_id)])
        return go(request, f"/film/{movie_id}")
    return go(request, f"/reihe/{rid}")


@app.get("/reihe/{reihe_id}", response_class=HTMLResponse)
async def reihe_page(request: Request, reihe_id: int, fehler: str = ""):
    r = db.reihe(reihe_id)
    if not r:
        return go(request, "/reihen")
    members = db.reihe_members(r)
    slots = []                                         # TMDB-Reihe: alle Teile, vorhandene verlinkt
    if r["kind"] == "tmdb" and r["parts"]:
        by_tmdb = {m["tmdb_id"]: m for m in members}
        for part in r["parts"]:
            slots.append({"part": part, "movie": by_tmdb.pop(part["tmdb_id"], None)})
        slots += [{"part": None, "movie": m} for m in by_tmdb.values()]
    else:
        slots = [{"part": None, "movie": m} for m in members]
    owned = sum(1 for x in slots if x["movie"] and x["movie"]["besitz"])
    offen = [x["part"] for x in slots if x["part"] and not (x["movie"] and x["movie"]["besitz"])]
    fehlt = sum(1 for p in offen if released(p))
    backdrop = r.get("backdrop_path") or next((m["backdrop_path"] for m in members if m.get("backdrop_path")), None)
    auto = [x for x in db.reihen() if x["kind"] == "tmdb"] if r["kind"] == "eigen" else []
    return render(request, "reihe.html", r=r, slots=slots, owned=owned, fehlt=fehlt,
                  angekuendigt=len(offen) - fehlt, members=members, backdrop=backdrop,
                  auto=auto, fehler=fehler, page="reihen")


@app.post("/reihe/{reihe_id}")
async def reihe_update(request: Request, reihe_id: int, name: str = Form(""), sort: str = Form("")):
    db.update_reihe(reihe_id, name=name, sort=sort)
    return go(request, f"/reihe/{reihe_id}")


@app.post("/reihe/{reihe_id}/loeschen")
async def reihe_delete(request: Request, reihe_id: int):
    r = db.reihe(reihe_id)
    if r and r["kind"] == "eigen":
        _drop_cover(r)
        db.delete_reihe(reihe_id)
    return go(request, "/reihen")


@app.get("/reihe/{reihe_id}/kandidaten", response_class=HTMLResponse)
async def reihe_candidates(request: Request, reihe_id: int, q: str = ""):
    r = db.reihe(reihe_id)
    found = []
    if r and r["kind"] == "eigen" and len(q.strip()) >= 2:
        inside = {m["id"] for m in db.reihe_members(r)}
        found = [m for m in db.search_any(q.strip(), limit=60) if m["id"] not in inside]
    return render(request, "partials/reihe_candidates.html", r=r, found=found, q=q)


@app.post("/reihe/{reihe_id}/titel")
async def reihe_add(request: Request, reihe_id: int):
    form = await request.form()
    picked = [int(v) for v in form.getlist("movie_id") if str(v).isdigit()][:300]
    von_reihe, zurueck = str(form.get("von_reihe") or ""), str(form.get("zurueck") or "")
    movie_id = str(picked[0]) if len(picked) == 1 else ""
    ids = list(picked)
    if von_reihe.isdigit() and (src := db.reihe(int(von_reihe))):
        ids += [m["id"] for m in db.reihe_members(src)]
    db.add_to_reihe(reihe_id, ids)
    if zurueck == "film" and movie_id.isdigit():
        return go(request, f"/film/{movie_id}")
    return go(request, f"/reihe/{reihe_id}")


@app.post("/reihe/{reihe_id}/titel/{movie_id}/entfernen")
async def reihe_remove(request: Request, reihe_id: int, movie_id: int, zurueck: str = Form("")):
    db.remove_from_reihe(reihe_id, movie_id)
    return go(request, f"/film/{movie_id}" if zurueck == "film" else f"/reihe/{reihe_id}")


@app.post("/reihe/{reihe_id}/titel/{movie_id}/schieben")
async def reihe_move(request: Request, reihe_id: int, movie_id: int, richtung: str = Form("")):
    db.move_in_reihe(reihe_id, movie_id, -1 if richtung == "vor" else 1)
    return go(request, f"/reihe/{reihe_id}#bearbeiten")


def _drop_cover(r: dict) -> None:
    if r.get("cover"):
        try:
            (COVER_DIR / r["cover"]).unlink(missing_ok=True)
        except OSError:
            pass


@app.post("/reihe/{reihe_id}/titelbild")
async def reihe_cover(request: Request, reihe_id: int, file: UploadFile):
    r = db.reihe(reihe_id)
    if not r:
        return go(request, "/reihen")
    raw = await file.read(MAX_COVER_BYTES + 1)
    ext = _image_ext(raw)
    if len(raw) > MAX_COVER_BYTES:
        return go(request, f"/reihe/{reihe_id}?fehler=gross")
    if not ext:
        return go(request, f"/reihe/{reihe_id}?fehler=format")
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    name = f"reihe-{reihe_id}-{os.urandom(4).hex()}.{ext}"   # neuer Name, damit kein alter Stand im Cache hängt
    (COVER_DIR / name).write_bytes(raw)
    _drop_cover(r)
    db.set_reihe_cover(reihe_id, name)
    return go(request, f"/reihe/{reihe_id}")


@app.post("/reihe/{reihe_id}/titelbild/loeschen")
async def reihe_cover_delete(request: Request, reihe_id: int):
    r = db.reihe(reihe_id)
    if r:
        _drop_cover(r)
        db.set_reihe_cover(reihe_id, None)
    return go(request, f"/reihe/{reihe_id}")


@app.get("/titelbild/{name}")
async def cover_file(name: str):
    import re
    path = COVER_DIR / name
    if not re.fullmatch(r"reihe-\d+-[0-9a-f]{8}\.(jpg|png|webp)", name) or not path.is_file():
        return Response(status_code=404)
    ext = name.rsplit(".", 1)[-1]
    return Response(path.read_bytes(), media_type=COVER_TYPES[ext],
                    headers={"Cache-Control": "private, max-age=31536000, immutable",
                             "X-Content-Type-Options": "nosniff"})


# ---------------- Daten ----------------
@app.get("/export.json")
async def export():
    body = json.dumps(db.export(), ensure_ascii=False, indent=1)
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="cinema_os_export.json"'})


@app.post("/import")
async def import_json(request: Request, file: UploadFile):
    raw = await file.read(MAX_RESTORE_BYTES + 1)
    try:
        if len(raw) > MAX_RESTORE_BYTES:
            raise ValueError("Sicherung zu groß")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Unbekanntes Format")
        added = db.import_data(data)
    except (ValueError, KeyError, TypeError, AttributeError):
        return go(request, "/einstellungen?importiert=-1")
    changed()
    return go(request, f"/einstellungen?importiert={added}")


# ---------------- Schnittstelle zum Erfassen (nur hinzufügen) ----------------
@app.get("/api/suche")
async def api_search(q: str = "", tv: int = 1, jahr: int | None = None):
    if not tmdb or not q.strip():
        return JSONResponse({"results": [], "error": None if tmdb else "Kein TMDB-Token"})
    try:
        res = await tmdb.search(q.strip()[:120], jahr, tv=bool(tv))
    except TMDBError as e:
        return JSONResponse({"results": [], "error": str(e)}, status_code=502)
    for r in res:
        r["owned_id"] = db.find_by_tmdb(r["tmdb_id"], r["media"])
        r.pop("overview", None)
    return JSONResponse({"results": res[:10]})


@app.get("/api/sammlung")
async def api_collection(q: str = "", media: str = ""):
    rows = db.list_movies(q=q.strip()[:120], only_owned=False, media=media if media in ("movie", "tv") else "",
                          limit=25)
    out = []
    for r in rows:
        full = db.get_movie(r["id"])
        out.append({"id": r["id"], "title": r["title"], "year": r.get("year"), "media": full.get("media"),
                    "tmdb_id": full.get("tmdb_id"),
                    "editions": [{k: e.get(k) for k in ("source", "kind", "season", "cut", "steelbook")}
                                 for e in full["editions"]]})
    return JSONResponse({"results": out})


@app.post("/api/discs")
async def api_add_discs(request: Request):
    """Mehrere Disc-Versionen anlegen. Bestehendes wird nie verändert oder gelöscht;
    gibt es beim Film schon eine Version mit gleicher Quelle (und Staffel), wird übersprungen."""
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "JSON erwartet"}, status_code=400)
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list) or not items or len(items) > 100:
        return JSONResponse({"error": "items: 1–100 Einträge"}, status_code=400)
    dry = bool(body.get("dry_run"))
    results = []
    for it in items:
        if not isinstance(it, dict):
            results.append({"status": "fehler", "error": "Eintrag ist kein Objekt"})
            continue
        media = "tv" if it.get("media") == "tv" else "movie"
        source = it.get("source") if it.get("source") in ("uhd", "bluray", "dvd", "vhs", "other", "apple", "amazon") else "dvd"
        from .player import normalize_link
        link = normalize_link(str(it.get("link") or ""))[:500] or None
        extra = {"deep_link": link,
                 "video": it.get("video") if it.get("video") in ("4K", "HD", "SD") else None,
                 "hdr": it.get("hdr") if it.get("hdr") in ("Dolby Vision", "HDR10+", "HDR10") else None,
                 "audio": it.get("audio") if it.get("audio") in ("Dolby Atmos", "DTS:X", "DTS-HD MA", "Dolby Digital Plus",
                                                                  "Dolby Digital 5.1", "Stereo") else None}
        season = str(it.get("season") or "").strip()[:20] or None
        tid = it.get("tmdb_id")
        tid = int(tid) if str(tid or "").isdigit() else None
        label = str(it.get("label") or it.get("title") or tid)[:120]
        try:
            if tid and tmdb:
                data = await tmdb.details(tid, media)
            elif it.get("title"):
                data = {"title": str(it["title"])[:200], "media": media,
                        "year": int(it["year"]) if str(it.get("year") or "").isdigit() else None}
            else:
                results.append({"label": label, "status": "fehler", "error": "tmdb_id oder title fehlt"})
                continue
        except TMDBError as e:
            results.append({"label": label, "status": "fehler", "error": str(e)})
            continue
        existing = db.find_by_tmdb(tid, media) if tid else None
        if existing:
            have = db.get_movie(existing)["editions"]
            same = [e for e in have if e["source"] == source and (e.get("season") or None) == season]
            if same:
                # nur leere Angaben auffüllen, nie etwas überschreiben
                fill = {k: v for k, v in extra.items() if v and not same[0].get(k)}
                if fill and not dry:
                    db.update_edition(same[0]["id"], fill)
                status = ("würde Angaben ergänzen" if dry else "Angaben ergänzt") if fill else "schon vorhanden"
                results.append({"label": label, "title": data["title"], "movie_id": existing, "status": status,
                                "fields": sorted(fill)})
                continue
        if dry:
            results.append({"label": label, "title": data["title"], "year": data.get("year"),
                            "status": "würde ergänzt" if existing else "würde neu angelegt"})
            continue
        movie_id = db.add_movie(data)
        db.add_edition(movie_id, {
            "source": source, "kind": "kauf",
            "video": (it.get("video") if it.get("video") in ("4K", "HD", "SD") else None)
                     or {"uhd": "4K", "bluray": "HD", "dvd": "SD", "vhs": "SD"}.get(source),
            "deep_link": link, "hdr": extra["hdr"], "audio": extra["audio"],
            "steelbook": bool(it.get("steelbook")), "cut": (str(it.get("cut") or "").strip()[:60] or None),
            "season": season if media == "tv" else None, "note": (str(it.get("note") or "").strip()[:300] or None),
            "ean": (str(it.get("ean") or "").strip()[:14] or None),
        })
        results.append({"label": label, "title": data["title"], "year": data.get("year"), "movie_id": movie_id,
                        "status": "ergänzt" if existing else "neu"})
    if not dry:
        changed()
    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return JSONResponse({"counts": counts, "results": results})


@app.post("/api/preise")
async def api_fill_prices(request: Request):
    """Preis, Kaufdatum und Bestellnummer bei vorhandenen Versionen nachtragen (z. B. aus dem Amazon-Datenexport).
    Füllt nur leere Felder, überschreibt und löscht nie etwas."""
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "JSON erwartet"}, status_code=400)
    items = body.get("items") if isinstance(body, dict) else None
    lines = body.get("lines") if isinstance(body, dict) else None
    if isinstance(lines, str):          # Kurzform „id preis jjmmtt;…“, mit Prüfsumme gegen Übertragungsfehler
        if hashlib.sha256(lines.encode()).hexdigest()[:12] != body.get("check"):
            return JSONResponse({"error": "Prüfsumme stimmt nicht"}, status_code=400)
        try:
            items = [{"id": int(i), "price": float(p), "date": f"20{d[:2]}-{d[2:4]}-{d[4:6]}"}
                     for i, p, d in (x.split() for x in lines.split(";") if x.strip())]
        except ValueError:
            return JSONResponse({"error": "lines: „id preis jjmmtt;…“ erwartet"}, status_code=400)
    if not isinstance(items, list) or not items or len(items) > 1000:
        return JSONResponse({"error": "items: 1–1000 Einträge"}, status_code=400)
    dry = bool(body.get("dry_run"))
    counts, problems, total = {}, [], 0.0
    for it in items:
        eid = it.get("id") if isinstance(it, dict) else None
        price = it.get("price") if isinstance(it, dict) else None
        ed = db.get_edition(eid) if isinstance(eid, int) and not isinstance(eid, bool) else None
        valid = isinstance(price, (int, float)) and not isinstance(price, bool) and 0 <= price < 10000
        if not ed or not valid:
            status = "fehler"
            problems.append({"id": eid, "error": "Version nicht gefunden" if not ed else "Preis ungültig"})
        elif ed["price"] is not None:
            status = "hat schon einen Preis"
        else:
            fill = {"price": round(float(price), 2)}
            date = str(it.get("date") or "")
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and not ed["purchase_date"]:
                fill["purchase_date"] = date
            order = str(it.get("order_id") or "").strip()[:40]
            if order and (not ed["order_id"] or ed["order_id"] == "liste"):
                fill["order_id"] = order
            if not dry:
                db.update_edition(eid, fill)
            total += fill["price"]
            status = "würde ergänzt" if dry else "ergänzt"
        counts[status] = counts.get(status, 0) + 1
    if not dry:
        changed()
    return JSONResponse({"counts": counts, "sum": round(total, 2), "problems": problems[:50]})


@app.post("/api/schaetzpreise")
async def api_estimates(request: Request):
    """Schätzwerte für Versionen ohne Kaufpreis setzen; echte Preise bleiben unberührt."""
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "JSON erwartet"}, status_code=400)
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list) or not items or len(items) > 500:
        return JSONResponse({"error": "items: 1–500 Einträge"}, status_code=400)
    done, bad = 0, []
    for it in items:
        try:
            eid = int(it["edition_id"])
            price = None if it.get("price") is None else float(it["price"])
            if price is not None and not 0 <= price <= 5000:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            bad.append(it)
            continue
        source = "recherche" if it.get("source") == "recherche" else "richtwert"
        if db.set_estimate(eid, price, source):
            done += 1
        else:
            bad.append(it)
    changed()
    return JSONResponse({"gesetzt": done, "fehler": bad[:20]})


@app.get("/api/stats")
async def api_stats():
    return JSONResponse(full_stats())


@app.get("/api/health")
async def health():
    return {"ok": True, "version": __version__, "tmdb": bool(tmdb), "mqtt": mqtt.ready.is_set()}


def _price(v: str) -> float | None:
    try:
        return round(float(v.replace("€", "").replace(",", ".").strip()), 2) if v.strip() else None
    except ValueError:
        return None
