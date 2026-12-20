"""Cinema OS – Web-App (FastAPI, servergerendert, läuft hinter HA Ingress)."""
import json
import logging
import random
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import __version__
from .config import DATA_DIR, load_settings
from .db import DIGITAL, KINDS, SOURCES, Database
from .mqtt import Publisher
from .tmdb import TMDB, TMDBError, poster_url

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", force=True)
logging.getLogger("cinema_os").info("Cinema OS %s startet", __import__("app").__version__)
HERE = Path(__file__).parent

settings = load_settings()
db = Database(DATA_DIR / "cinema_os.db")
tmdb = TMDB(settings.tmdb_token, settings.language, settings.region) if settings.tmdb_enabled else None
mqtt = Publisher()


@asynccontextmanager
async def lifespan(_app):
    mqtt.start(db.stats)
    yield
    mqtt.stop()


app = FastAPI(title="Cinema OS", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
templates.env.globals.update(SOURCES=SOURCES, KINDS=KINDS, version=__version__, poster=poster_url)
templates.env.filters["euro"] = lambda v: f"{v:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".") \
    if v is not None else "–"
templates.env.filters["datum"] = lambda d: ".".join(reversed(d[:10].split("-"))) if d else ""
templates.env.filters["runtime"] = lambda m: f"{m // 60} Std. {m % 60} Min." if m else ""


def base(request: Request) -> str:
    """Ingress-Präfix, damit alle Links hinter /api/hassio_ingress/<token> funktionieren."""
    return request.headers.get("X-Ingress-Path", "").rstrip("/")


def render(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, {"base": base(request), "tmdb_on": bool(tmdb), **ctx})


def go(request: Request, path: str):
    return RedirectResponse(base(request) + path, status_code=303)


def changed():
    mqtt.publish(db.stats())


# ---------------- Seiten ----------------
@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    galleries = []
    for tag in db.tags():
        if tag["on_home"]:
            galleries.append({"tag": tag, "movies": db.list_movies(tag=tag["id"], sort="tagged", limit=30)})
    pool = [m for g in galleries for m in g["movies"] if m.get("backdrop_path")]
    latest = db.list_movies(only_owned=True, limit=24)
    if pool:
        featured, eyebrow = random.choice(pool), "Aus deinen Lieblingsfilmen"
    else:
        featured = next((m for m in latest if m.get("backdrop_path")), latest[0] if latest else None)
        eyebrow = "Zuletzt hinzugefügt"
    return render(request, "home.html", stats=db.stats(), galleries=galleries, featured=featured,
                  eyebrow=eyebrow, has_movies=bool(latest), page="home")


@app.get("/sammlung", response_class=HTMLResponse)
async def collection(request: Request, q: str = "", genre: str = "", source: str = "",
                     sort: str = "added", alle: int = 0, kategorie: str = ""):
    tag = int(kategorie) if kategorie.isdigit() else None
    movies = db.list_movies(q=q, genre=genre, source=source, sort=sort, only_owned=not alle and not tag, tag=tag)
    ctx = dict(movies=movies, q=q, genre=genre, source=source, sort=sort, alle=alle, kategorie=tag,
               genres=db.genres(), tags=db.tags(), page="collection")
    if request.headers.get("HX-Request") and request.headers.get("HX-Target") == "grid":
        return render(request, "partials/grid.html", **ctx)
    return render(request, "collection.html", **ctx)


@app.get("/film/{movie_id}", response_class=HTMLResponse)
async def movie_page(request: Request, movie_id: int):
    movie = db.get_movie(movie_id)
    if not movie:
        return go(request, "/sammlung")
    return render(request, "movie.html", m=movie, digital=DIGITAL, tags=db.tags(), page="collection")


@app.get("/hinzufuegen", response_class=HTMLResponse)
async def add_page(request: Request, q: str = "", jahr: str = ""):
    results, error = [], None
    if q and tmdb:
        try:
            results = await tmdb.search(q, int(jahr) if jahr.isdigit() else None)
            for r in results:
                r["owned_id"] = db.find_by_tmdb(r["tmdb_id"])
        except TMDBError as e:
            error = str(e)
    ctx = dict(q=q, jahr=jahr, results=results, error=error, page="add")
    if request.headers.get("HX-Request"):
        return render(request, "partials/search_results.html", **ctx)
    return render(request, "add.html", **ctx)


@app.post("/hinzufuegen")
async def add_movie(request: Request, tmdb_id: int | None = Form(None), title: str = Form(""),
                    year: str = Form(""), source: str = Form("apple"), kind: str = Form("kauf"),
                    price: str = Form(""), purchase_date: str = Form(""), video: str = Form("")):
    if tmdb_id and tmdb:
        try:
            data = await tmdb.details(tmdb_id)
        except TMDBError:
            data = {"tmdb_id": tmdb_id, "title": title or f"TMDB {tmdb_id}",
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
    })
    changed()
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/ausgabe")
async def add_edition(request: Request, movie_id: int, source: str = Form(...), kind: str = Form("kauf"),
                      price: str = Form(""), purchase_date: str = Form(""), video: str = Form(""),
                      hdr: str = Form(""), audio: str = Form(""), cut: str = Form(""),
                      steelbook: str = Form(""), deep_link: str = Form(""), note: str = Form("")):
    if db.get_movie(movie_id):
        db.add_edition(movie_id, dict(source=source, kind=kind, price=_price(price), purchase_date=purchase_date,
                                      video=video, hdr=hdr, audio=audio, cut=cut, steelbook=bool(steelbook),
                                      deep_link=deep_link.strip(), note=note))
        changed()
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/ausgabe/{edition_id}")
async def update_edition(request: Request, movie_id: int, edition_id: int, source: str = Form(...),
                         kind: str = Form("kauf"), price: str = Form(""), purchase_date: str = Form(""),
                         video: str = Form(""), hdr: str = Form(""), audio: str = Form(""), cut: str = Form(""),
                         steelbook: str = Form(""), deep_link: str = Form(""), note: str = Form("")):
    movie = db.get_movie(movie_id)
    if movie and any(e["id"] == edition_id for e in movie["editions"]):
        db.update_edition(edition_id, dict(
            source=source if source in SOURCES else "other", kind=kind if kind in KINDS else "kauf",
            price=_price(price), purchase_date=purchase_date, video=video, hdr=hdr, audio=audio, cut=cut,
            steelbook=bool(steelbook), deep_link=deep_link.strip(), note=note))
        changed()
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/ausgabe/{edition_id}/loeschen")
async def delete_edition(request: Request, movie_id: int, edition_id: int):
    db.delete_edition(edition_id)
    changed()
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/gesehen")
async def toggle_watched(request: Request, movie_id: int):
    db.toggle_watched(movie_id)
    changed()
    return go(request, f"/film/{movie_id}")


@app.post("/film/{movie_id}/loeschen")
async def delete_movie(request: Request, movie_id: int):
    db.delete_movie(movie_id)
    changed()
    return go(request, "/sammlung")


@app.post("/film/{movie_id}/kategorie/{tag_id}")
async def toggle_tag(request: Request, movie_id: int, tag_id: int):
    db.toggle_tag(movie_id, tag_id)
    if request.headers.get("HX-Request"):
        return render(request, "partials/movie_tags.html", m=db.get_movie(movie_id), tags=db.tags())
    return go(request, f"/film/{movie_id}")


@app.post("/kategorien")
async def add_tag(request: Request, name: str = Form(...), color: str = Form(""), on_home: str = Form("")):
    db.add_tag(name, color or None, bool(on_home))
    return go(request, "/einstellungen#kategorien")


@app.post("/kategorien/{tag_id}")
async def update_tag(request: Request, tag_id: int, name: str = Form(...), color: str = Form("#e8b04a"),
                     on_home: str = Form("")):
    db.update_tag(tag_id, name, color, bool(on_home))
    return go(request, "/einstellungen#kategorien")


@app.post("/kategorien/{tag_id}/loeschen")
async def delete_tag(request: Request, tag_id: int):
    db.delete_tag(tag_id)
    return go(request, "/einstellungen#kategorien")


@app.get("/einstellungen", response_class=HTMLResponse)
async def settings_page(request: Request, importiert: int | None = None):
    return render(request, "settings.html", stats=db.stats(), mqtt_on=mqtt.ready.is_set(), tags=db.tags(),
                  importiert=importiert, page="settings")


# ---------------- Daten ----------------
@app.get("/export.json")
async def export():
    body = json.dumps(db.export(), ensure_ascii=False, indent=1)
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="cinema_os_export.json"'})


@app.post("/import")
async def import_json(request: Request, file: UploadFile):
    try:
        added = db.import_data(json.loads(await file.read()))
    except (ValueError, KeyError):
        return go(request, "/einstellungen?importiert=-1")
    changed()
    return go(request, f"/einstellungen?importiert={added}")


@app.get("/api/stats")
async def api_stats():
    return JSONResponse(db.stats())


@app.get("/api/health")
async def health():
    return {"ok": True, "version": __version__, "tmdb": bool(tmdb), "mqtt": mqtt.ready.is_set()}


def _price(v: str) -> float | None:
    try:
        return round(float(v.replace("€", "").replace(",", ".").strip()), 2) if v.strip() else None
    except ValueError:
        return None
