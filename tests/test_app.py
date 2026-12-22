import importlib
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cinema_os"))

DETAILS = {
    "id": 335984, "title": "Blade Runner 2049", "original_title": "Blade Runner 2049",
    "release_date": "2017-10-04", "runtime": 164, "overview": "K entdeckt ein Geheimnis.",
    "genres": [{"id": 878, "name": "Science Fiction"}, {"id": 18, "name": "Drama"}],
    "poster_path": "/p.jpg", "backdrop_path": "/b.jpg", "vote_average": 7.5,
    "belongs_to_collection": {"name": "Blade Runner Filmreihe"},
    "credits": {"cast": [{"name": "Ryan Gosling"}, {"name": "Harrison Ford"}],
                "crew": [{"name": "Denis Villeneuve", "job": "Director"}]},
    "videos": {"results": [{"site": "YouTube", "type": "Trailer", "key": "abc", "iso_639_1": "de", "official": True}]},
}
SEARCH = {"results": [{"id": 335984, "title": "Blade Runner 2049", "original_title": "Blade Runner 2049",
                       "release_date": "2017-10-04", "overview": "…", "poster_path": "/p.jpg", "vote_average": 7.5}]}
CALLS = []


def fake_tmdb(request: httpx.Request) -> httpx.Response:
    CALLS.append(request)
    if request.url.path.endswith("/search/movie"):
        return httpx.Response(200, json=SEARCH)
    if request.url.path.endswith("/movie/335984"):
        return httpx.Response(200, json=DETAILS)
    return httpx.Response(404, json={})


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CINEMA_DATA", str(tmp_path))
    monkeypatch.setenv("TMDB_TOKEN", "test")
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    main = importlib.import_module("app.main")
    from app.tmdb import TMDB
    main.tmdb = TMDB("test", transport=httpx.MockTransport(fake_tmdb))
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        c.main = main
        yield c


def test_empty_home(client):
    r = client.get("/")
    assert r.status_code == 200 and "Ersten Film hinzufügen" in r.text


def test_search_marks_owned_and_add_flow(client):
    r = client.get("/hinzufuegen", params={"q": "Blade Runner 2049 [dt./OV]"}, headers={"HX-Request": "true"})
    assert "Blade Runner 2049" in r.text and "Schon in der Sammlung" not in r.text
    assert CALLS[-1].url.params["query"] == "Blade Runner 2049"
    assert CALLS[-1].headers["Authorization"] == "Bearer test"

    r = client.post("/hinzufuegen", data={"tmdb_id": 335984, "source": "apple", "kind": "kauf",
                                          "price": "13,99", "video": "4K"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/film/1"
    page = client.get("/film/1").text
    for text in ["Blade Runner 2049", "Denis Villeneuve", "Ryan Gosling", "13,99 €", "4K", "Blade Runner Filmreihe"]:
        assert text in page

    # zweite Version desselben Films: keine Dublette
    client.post("/hinzufuegen", data={"tmdb_id": 335984, "source": "uhd", "kind": "kauf"})
    m = client.main.db.get_movie(1)
    assert len(m["editions"]) == 2 and len(client.main.db.list_movies()) == 1
    r = client.get("/hinzufuegen", params={"q": "Blade Runner 2049"}, headers={"HX-Request": "true"})
    assert "Schon in der Sammlung" in r.text


def test_rentals_not_counted(client):
    db = client.main.db
    a = db.add_movie({"title": "Amrum", "year": 2025})
    db.add_edition(a, {"source": "amazon", "kind": "leihe", "price": 4.99})
    b = db.add_movie({"title": "Everest", "year": 2015})
    db.add_edition(b, {"source": "amazon", "kind": "offen", "price": 8.99})
    s = db.stats()
    assert s["movies"] == 1 and s["amazon"] == 1 and s["pending"] == 1 and s["value"] == 8.99
    assert [m["title"] for m in db.list_movies(only_owned=True)] == ["Everest"]
    assert len(db.list_movies()) == 2


def test_collection_filters_and_ingress_links(client):
    db = client.main.db
    for t, src, g in [("Dune", "apple", "Science Fiction"), ("Drive", "amazon", "Thriller")]:
        mid = db.add_movie({"title": t, "genres": [g]})
        db.add_edition(mid, {"source": src})
    h = {"X-Ingress-Path": "/api/hassio_ingress/xyz"}
    r = client.get("/sammlung", params={"source": "amazon"}, headers=h)
    assert "Drive" in r.text and ">Dune<" not in r.text
    assert 'href="/api/hassio_ingress/xyz/film/' in r.text
    assert 'src="/api/hassio_ingress/xyz/static/htmx.min.js"' in r.text
    r = client.get("/sammlung", params={"genre": "Science Fiction"}, headers={**h, "HX-Request": "true", "HX-Target": "grid"})
    assert "Dune" in r.text and "<html" not in r.text
    r = client.post("/film/1/gesehen", headers=h, follow_redirects=False)
    assert r.headers["location"] == "/api/hassio_ingress/xyz/film/1"


def test_export_import_roundtrip(client, tmp_path):
    db = client.main.db
    mid = db.add_movie({"title": "Godzilla Minus One", "tmdb_id": 940721, "genres": ["Action"]})
    db.add_edition(mid, {"source": "apple", "order_id": "MQQ7XVSQVF", "price": 11.99})
    export = client.get("/export.json").json()
    assert export["movies"][0]["title"] == "Godzilla Minus One"
    # erneutes Einspielen erzeugt keine Dubletten
    r = client.post("/import", files={"file": ("e.json", json.dumps(export), "application/json")}, follow_redirects=False)
    assert r.headers["location"].endswith("importiert=0")
    assert len(db.get_movie(mid)["editions"]) == 1


def test_manual_add_without_tmdb(client):
    client.main.tmdb = None
    r = client.get("/hinzufuegen")
    assert "Kein TMDB-Token" in r.text
    client.post("/hinzufuegen", data={"title": "Heimvideo", "year": "1998", "source": "dvd"})
    assert client.main.db.list_movies()[0]["title"] == "Heimvideo"


def test_mqtt_discovery_payloads():
    from app.mqtt import discovery_messages, state_payload
    msgs = dict(discovery_messages())
    cfg = msgs["homeassistant/sensor/cinema_os/movies/config"]
    assert cfg["default_entity_id"] == "sensor.cinema_os_movies" and cfg["unit_of_measurement"] == "Filme"
    assert msgs["homeassistant/sensor/cinema_os/collection_value/config"]["device_class"] == "monetary"
    p = state_payload({"movies": 3, "apple": 2, "amazon": 1, "physical": 0, "uhd": 1, "unwatched": 2,
                       "pending": 0, "value": 30.5, "latest_title": None, "latest_source": None})
    assert p["latest_movie"] == "–" and p["4k_movies"] == 1


def test_clean_title():
    from app.tmdb import clean_title, year_in_title
    assert clean_title("Steve Jobs [dt./OV]") == "Steve Jobs"
    assert clean_title("The Odyssey (2026)") == "The Odyssey" and year_in_title("The Odyssey (2026)") == 2026
    assert clean_title("Mission: Impossible - The Final Reckoning") == "Mission: Impossible - The Final Reckoning"


def test_edit_edition(client):
    db = client.main.db
    mid = db.add_movie({"title": "F1"})
    eid = db.add_edition(mid, {"source": "apple", "kind": "kauf", "price": 19.99, "video": "4K"})
    page = client.get(f"/film/{mid}").text
    assert "Bearbeiten" in page and 'value="19,99"' in page
    client.post(f"/film/{mid}/ausgabe/{eid}", data={"source": "apple", "kind": "kauf", "price": "17,99",
                "video": "4K", "hdr": "Dolby Vision", "audio": "Dolby Atmos", "purchase_date": "2026-12-20"})
    e = db.get_movie(mid)["editions"][0]
    assert (e["price"], e["hdr"], e["audio"], e["purchase_date"]) == (17.99, "Dolby Vision", "Dolby Atmos", "2026-12-20")
    # fremde Ausgabe-ID wird ignoriert
    other = db.add_movie({"title": "Drive"}); oid = db.add_edition(other, {"source": "amazon", "price": 5.99})
    client.post(f"/film/{mid}/ausgabe/{oid}", data={"source": "dvd", "price": "1"})
    assert db.get_movie(other)["editions"][0]["source"] == "amazon"


def test_categories_and_home_gallery(client):
    db = client.main.db
    tags = {t["name"]: t for t in db.tags()}
    assert set(tags) == {"Alltime Favorite", "Guilty Pleasure"} and tags["Alltime Favorite"]["on_home"]
    fav = tags["Alltime Favorite"]["id"]
    mid = db.add_movie({"title": "Blade Runner 2049", "backdrop_path": "/b.jpg"})
    db.add_edition(mid, {"source": "apple"})
    home = client.get("/").text
    assert "Noch nichts in „Alltime Favorite“" in home
    # per HTMX zuordnen
    r = client.post(f"/film/{mid}/kategorie/{fav}", headers={"HX-Request": "true"})
    assert "✓ Alltime Favorite" in r.text and "<html" not in r.text
    home = client.get("/").text
    assert "Aus deinen Lieblingsfilmen" in home and "Blade Runner 2049" in home
    assert client.get("/sammlung", params={"kategorie": fav}).text.count('class="poster') == 1
    # eigene Kategorie anlegen, umbenennen, auf Home, löschen
    client.post("/kategorien", data={"name": "Weihnachtsfilme", "color": "#5cc98a", "on_home": "1"})
    new = next(t for t in db.tags() if t["name"] == "Weihnachtsfilme")
    client.post(f"/kategorien/{new['id']}", data={"name": "X-Mas", "color": "#ff0000"})
    t = next(t for t in db.tags() if t["id"] == new["id"])
    assert t["name"] == "X-Mas" and not t["on_home"]
    client.post(f"/kategorien/{new['id']}/loeschen")
    assert all(t["id"] != new["id"] for t in db.tags())
    # Export enthält Kategorien, erneuter Import dupliziert nichts
    exp = client.get("/export.json").json()
    assert exp["movie_tags"][0]["tag_id"] == fav
    client.post("/import", files={"file": ("e.json", json.dumps(exp), "application/json")})
    assert len(db.tags()) == 2 and db.tags()[0]["count"] == 1
    # entfernen
    client.post(f"/film/{mid}/kategorie/{fav}")
    assert db.get_movie(mid)["tag_ids"] == []


def test_home_poster_swaps_hero(client):
    db = client.main.db
    a = db.add_movie({"title": "Film A", "backdrop_path": "/a.jpg"})
    b = db.add_movie({"title": "Film B", "overview": "Zweiter Film"})
    for mid in (a, b):
        db.add_edition(mid, {"source": "apple", "kind": "kauf"})
    fav = next(t["id"] for t in db.tags() if t["on_home"])
    db.toggle_tag(a, fav); db.toggle_tag(b, fav)
    home = client.get("/").text
    assert 'id="hero"' in home and f'data-pick="/kopf/{b}"' in home
    part = client.get(f"/kopf/{b}", headers={"HX-Request": "true"}).text
    assert 'id="hero"' in part and "Film B" in part and "Zweiter Film" in part and "<html" not in part
    assert client.get("/kopf/9999").status_code == 404


def test_restore_into_empty_app_keeps_everything(client, tmp_path):
    from app.db import Database
    src, dst = client.main.db, Database(tmp_path / "neu" / "neu.db")
    mid = src.add_movie({"title": "Avatar", "tmdb_id": 19995})
    for e in ({"source": "bluray", "note": "Standard"}, {"source": "bluray", "steelbook": True},
              {"source": "bluray", "note": "3D"}, {"source": "bluray", "note": "3D"},
              {"source": "dvd", "season": "1"}, {"source": "dvd", "season": "2"}):
        src.add_edition(mid, e)
    src.toggle_watched(mid)
    src.set_omdb(mid, "tt0499549", {"imdb": "7.9"})
    with src.conn() as c:
        c.execute("UPDATE movies SET added_at='2020-01-01T00:00:00+00:00'")
        c.execute("UPDATE editions SET created_at='2020-01-02T00:00:00+00:00'")
    data = json.loads(json.dumps(src.export()))
    assert dst.import_data(data) == 1
    drop = ("id", "movie_id", "updated_at")
    strip = lambda rows: sorted(json.dumps({k: v for k, v in r.items() if k not in drop}, sort_keys=True) for r in rows)
    out = dst.export()
    assert strip(out["editions"]) == strip(data["editions"]) and strip(out["movies"]) == strip(data["movies"])
    # inzwischen ergänzte Angaben: erneutes Einspielen legt nichts doppelt an und überschreibt nichts
    first = dst.export()["editions"][0]["id"]
    dst.update_edition(first, {"audio": "Dolby Atmos"})
    assert dst.import_data(data) == 0
    eds = dst.export()["editions"]
    assert len(eds) == 6 and eds[0]["audio"] == "Dolby Atmos"
