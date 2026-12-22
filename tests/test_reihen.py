import asyncio
import importlib
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cinema_os"))


def movie(i, title, year, coll=True):
    return {"id": i, "title": title, "original_title": title, "release_date": f"{year}-05-01", "runtime": 100,
            "overview": "", "genres": [], "poster_path": f"/p{i}.jpg", "backdrop_path": f"/b{i}.jpg",
            "vote_average": 7, "credits": {"cast": [], "crew": []}, "videos": {"results": []},
            "belongs_to_collection": {"id": 10, "name": "Testreihe – Filmreihe"} if coll else None}


MOVIES = {1: movie(1, "Teil Eins", 2001), 2: movie(2, "Teil Zwei", 2004), 3: movie(3, "Teil Drei", 2008),
          7: movie(7, "Einzelfilm", 2010, coll=False)}
COLLECTION = {"id": 10, "name": "Testreihe – Filmreihe", "overview": "Drei Teile.", "poster_path": "/cp.jpg",
              "backdrop_path": "/cb.jpg",
              "parts": [{"id": 3, "title": "Teil Drei", "release_date": "2008-05-01", "poster_path": "/p3.jpg"},
                        {"id": 1, "title": "Teil Eins", "release_date": "2001-05-01", "poster_path": "/p1.jpg"},
                        {"id": 2, "title": "Teil Zwei", "release_date": "2004-05-01", "poster_path": "/p2.jpg"},
                        {"id": 4, "title": "Teil Vier", "release_date": "2099-01-01", "poster_path": None}]}


def fake(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/collection/10"):
        return httpx.Response(200, json=COLLECTION)
    for i, d in MOVIES.items():
        if path.endswith(f"/movie/{i}"):
            return httpx.Response(200, json=d)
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
    main.tmdb = TMDB("test", transport=httpx.MockTransport(fake))
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        c.main = main
        yield c


def add(client, tmdb_id):
    client.post("/hinzufuegen", data={"tmdb_id": str(tmdb_id), "source": "apple"})
    return client.main.db.find_by_tmdb(tmdb_id)


def sync(client):
    import time
    for _ in range(100):                     # ein Abgleich im Hintergrund (nach dem Hinzufügen) erst abwarten
        if not client.main._reihen_busy:
            break
        time.sleep(0.02)
    asyncio.run(client.main.sync_reihen())


def test_tmdb_reihe_groups_and_shows_missing(client):
    a, b, solo = add(client, 1), add(client, 2), add(client, 7)
    sync(client)
    db = client.main.db
    [r] = [x for x in db.reihen() if x["kind"] == "tmdb"]
    assert r["count"] == 2 and len(r["parts"]) == 4

    flat = client.get("/sammlung", params={"f": "1"}).text
    assert "Teil Eins" in flat and "reihe-card" not in flat
    grouped = client.get("/sammlung", params={"f": "1", "reihen": "1"})
    assert "reihe-card" in grouped.text and "2 von 4" in grouped.text and "Einzelfilm" in grouped.text
    assert f'href="/film/{a}"' not in grouped.text            # steckt jetzt in der Kachel
    # die Einstellung bleibt erhalten
    assert "reihe-card" in client.get("/sammlung").text

    page = client.get(f"/reihe/{r['id']}").text
    assert "2</b> von 4" in page and "Teil Drei" in page and "fehlt" in page and "angekündigt" in page
    assert page.index("Teil Eins") < page.index("Teil Zwei") < page.index("Teil Drei")
    assert "hinzufuegen?q=Teil%20Drei&jahr=2008" in page
    assert f"/reihe/{r['id']}" in client.get(f"/film/{a}").text


def test_old_entries_get_collection_id(client):
    a = add(client, 1)
    with client.main.db.conn() as c:                       # Stand vor 0.6.4: nur der Name war gespeichert
        c.execute("UPDATE movies SET collection_id=NULL WHERE id=?", (a,))
    solo = add(client, 7)
    sync(client)
    m = client.main.db.get_movie(a)
    assert m["collection_id"] == 10 and client.main.db.get_movie(solo)["collection_id"] is None


def test_own_universe_order_and_priority(client):
    a, b, solo = add(client, 1), add(client, 2), add(client, 7)
    sync(client)
    r = client.post("/reihen", data={"name": "Mein Universum"}, follow_redirects=False)
    rid = int(r.headers["location"].rsplit("/", 1)[1])
    tmdb_r = [x for x in client.main.db.reihen() if x["kind"] == "tmdb"][0]
    client.post(f"/reihe/{rid}/titel", data={"von_reihe": str(tmdb_r["id"])})
    client.post(f"/reihe/{rid}/titel", data={"movie_id": str(solo)})
    page = client.get(f"/reihe/{rid}").text
    assert "3</b> Titel" in page and page.index("Teil Eins") < page.index("Einzelfilm")

    client.post(f"/reihe/{rid}/titel/{solo}/schieben", data={"richtung": "vor"})
    client.post(f"/reihe/{rid}/titel/{solo}/schieben", data={"richtung": "vor"})
    u = client.main.db.reihe(rid)
    assert u["sort"] == "manual" and [m["id"] for m in client.main.db.reihe_members(u)] == [solo, a, b]

    # eigenes Universum geht der TMDB-Reihe vor: eine Kachel mit allen drei
    grouped = client.get("/sammlung", params={"f": "1", "reihen": "1"}).text
    assert grouped.count("reihe-card") == 1 and "Mein Universum" in grouped and "3 Titel" in grouped

    # Suche nach Kandidaten zeigt nur, was noch fehlt
    client.post(f"/reihe/{rid}/titel/{solo}/entfernen")
    cands = client.get(f"/reihe/{rid}/kandidaten", params={"q": "Einzel"}).text
    assert "Einzelfilm" in cands
    assert "Teil Eins" not in client.get(f"/reihe/{rid}/kandidaten", params={"q": "Teil"}).text

    # mehrere auf einmal, Suche findet auch über die Inhaltsangabe (Ableger ohne gemeinsamen Titel)
    with client.main.db.conn() as c:
        c.execute("UPDATE movies SET overview='Ein Ableger von Teil Eins.' WHERE id=?", (solo,))
    cands = client.get(f"/reihe/{rid}/kandidaten", params={"q": "Teil Eins"}).text
    assert "Einzelfilm" in cands and "Ausgewählte hinzufügen" in cands
    r2 = client.main.db.add_reihe("Mehrfach")
    client.post(f"/reihe/{r2}/titel", data={"movie_id": [str(a), str(b), str(solo)]})
    assert len(client.main.db.reihe_members(client.main.db.reihe(r2))) == 3

    # vom Film aus anlegen und zuordnen
    client.post("/reihen", data={"name": "Zweites", "movie_id": str(solo)})
    assert "Zweites" in client.get(f"/film/{solo}").text

    exported = client.get("/export.json").json()
    assert {x["name"] for x in exported["reihen"]} == {"Mein Universum", "Zweites", "Mehrfach"}

    client.post(f"/reihe/{rid}/loeschen")
    assert client.main.db.reihe(rid) is None and client.main.db.get_movie(a)


def test_cover_upload_validates(client):
    rid = client.main.db.add_reihe("Bilder")
    bad = client.post(f"/reihe/{rid}/titelbild", files={"file": ("x.jpg", b"<svg></svg>", "image/jpeg")},
                      follow_redirects=False)
    assert "fehler=format" in bad.headers["location"] and not client.main.db.reihe(rid)["cover"]
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 100
    client.post(f"/reihe/{rid}/titelbild", files={"file": ("x.png", png, "image/png")})
    cover = client.main.db.reihe(rid)["cover"]
    assert cover.endswith(".png")
    got = client.get(f"/titelbild/{cover}")
    assert got.status_code == 200 and got.headers["content-type"] == "image/png" and got.content == png
    assert client.get("/titelbild/..%2Fcinema_os.db").status_code == 404
    assert client.get("/titelbild/reihe-1-zzzz.png").status_code == 404
    client.post(f"/reihe/{rid}/titelbild/loeschen")
    assert client.get(f"/titelbild/{cover}").status_code == 404


def test_rentals_do_not_count_as_owned(client):
    a, b = add(client, 1), add(client, 2)
    db = client.main.db
    with db.conn() as c:
        c.execute("UPDATE editions SET kind='leihe' WHERE movie_id=?", (b,))
    sync(client)
    [r] = [x for x in db.reihen() if x["kind"] == "tmdb"]
    assert r["count"] == 1
    page = client.get(f"/reihe/{r['id']}").text
    assert "1</b> von 4" in page and "2 fehlen" in page and "1 angekündigt" in page and "geliehen" in page
    grouped = client.get("/sammlung", params={"f": "1", "reihen": "1", "alle": "1"}).text
    assert "1 von 4" in grouped
    with db.conn() as c:
        c.execute("UPDATE editions SET kind='leihe'")
    assert not [x for x in db.reihen() if x["kind"] == "tmdb"]
