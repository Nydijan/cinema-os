"""Mail-Import: Belege lesen, abgleichen, Prüfliste."""
import importlib
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cinema_os"))
FIX = Path(__file__).parent / "fixtures"

MOVIES = {  # TMDB-Attrappe: Titel → (id, Jahr)
    "Asteroid City": (747188, 2023), "Everest": (253412, 2015), "Steve Jobs": (321697, 2015),
    "Der Mandant": (50014, 2011), "Suzume": (916224, 2022), "The Odyssey": (1061474, 2026),
}
BY_ID = {v[0]: (k, v[1]) for k, v in MOVIES.items()}


def fake_tmdb(request: httpx.Request) -> httpx.Response:
    p = request.url.path
    if p.endswith("/search/movie"):
        q = request.url.params["query"].lower()
        hits = [{"id": i, "title": t, "original_title": t, "release_date": f"{y}-01-01", "overview": "",
                 "poster_path": "/p.jpg"} for t, (i, y) in MOVIES.items() if q in t.lower() or t.lower() in q]
        if q == "everest":   # zweiter, älterer Everest-Film → Jahr entscheidet nicht, Belege ohne Jahr
            hits.append({"id": 9999, "title": "Everest", "original_title": "Everest", "release_date": "1998-01-01",
                         "overview": "", "poster_path": None})
        return httpx.Response(200, json={"results": hits})
    mid = int(p.rsplit("/", 1)[-1]) if p.rsplit("/", 1)[-1].isdigit() else 0
    if mid in BY_ID:
        t, y = BY_ID[mid]
        return httpx.Response(200, json={"id": mid, "title": t, "original_title": t, "release_date": f"{y}-05-01",
                                         "runtime": 100, "genres": [], "credits": {}, "videos": {}})
    return httpx.Response(404, json={})


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CINEMA_DATA", str(tmp_path))
    monkeypatch.setenv("TMDB_TOKEN", "test")
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    for mod in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[mod]
    main = importlib.import_module("app.main")
    from app import importer as imp
    from app.tmdb import TMDB

    async def no_itunes(store_id):
        return {"1691416888": 2023, "469286588": 2011}.get(store_id)
    monkeypatch.setattr(imp, "itunes_year", no_itunes)
    main.tmdb = TMDB("test", transport=httpx.MockTransport(fake_tmdb))
    main.importer.notify = lambda t, m: main.NOTES.append((t, m))
    main.NOTES = []
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        c.main = main
        yield c


def upload(client, *names):
    files = [("files", (n, (FIX / n).read_bytes(), "message/rfc822")) for n in names]
    return client.post("/import/dateien", files=files)


def test_apple_purchase_is_imported_directly(client):
    r = upload(client, "apple_kauf.eml")
    assert r.status_code == 200 and "1 neue Positionen, 1 direkt übernommen" in r.text
    movies = client.main.db.list_movies()
    assert [m["title"] for m in movies] == ["Asteroid City"]
    ed = client.main.db.get_movie(movies[0]["id"])["editions"][0]
    assert ed["source"] == "apple" and ed["kind"] == "kauf" and ed["price"] == 3.99
    assert client.main.NOTES and "Asteroid City" in client.main.NOTES[0][1]


def test_same_receipt_twice_is_skipped(client):
    upload(client, "apple_kauf.eml")
    r = upload(client, "apple_kauf.eml")
    assert "0 neue Positionen" in r.text
    assert len(client.main.db.list_movies()) == 1
    r = upload(client, "apple_kauf_nur_html.eml")        # anderer Beleg, nur HTML-Teil
    assert "1 neue Positionen" in r.text
    assert {m["title"] for m in client.main.db.list_movies()} == {"Asteroid City", "The Odyssey"}


def test_apple_rental_counts_as_rental(client):
    upload(client, "apple_leihe.eml")
    m = client.main.db.list_movies(only_owned=False)
    assert [x["title"] for x in m] == ["Der Mandant"]
    assert client.main.db.stats()["movies"] == 0            # Leihfilme zählen nicht zur Sammlung


def test_amazon_video_goes_to_review_queue(client):
    upload(client, "amazon_everest.eml", "amazon_steve_jobs.eml")
    assert client.main.db.list_movies(only_owned=False) == []
    page = client.get("/import")
    assert "Kauf oder Leihe?" in page.text and "Everest" in page.text and "Steve Jobs" in page.text
    assert ">2</span>" in page.text                        # Zähler in der Navigation
    items = {i["raw_title"]: i for i in client.main.db.list_imports()}
    assert items["Steve Jobs [dt./OV]"]["tmdb_id"] == 321697
    assert items["Everest"]["confidence"] < 0.9             # zwei Everest-Filme → nicht sicher


def test_bulk_accept_and_ignore(client):
    upload(client, "amazon_everest.eml", "amazon_steve_jobs.eml")
    items = {i["raw_title"]: i["id"] for i in client.main.db.list_imports()}
    client.post("/import/sammel", data={"id": [items["Steve Jobs [dt./OV]"]], "aktion": "leihe"})
    client.post("/import/sammel", data={"id": [items["Everest"]], "aktion": "ignorieren"})
    assert client.main.db.list_imports() == []
    m = client.main.db.list_movies(only_owned=False)
    assert [x["title"] for x in m] == ["Steve Jobs"]
    assert client.main.db.get_movie(m[0]["id"])["editions"][0]["kind"] == "leihe"
    assert client.main.db.import_counts() == {"imported": 1, "ignored": 1}


def test_pick_other_match(client):
    upload(client, "amazon_everest.eml")
    iid = client.main.db.list_imports()[0]["id"]
    r = client.get(f"/import/{iid}/suche")
    assert r.status_code == 200 and "Als Kauf übernehmen" in r.text
    r = client.post(f"/import/{iid}/uebernehmen", data={"tmdb_id": 253412, "kind": "kauf"}, follow_redirects=False)
    assert r.status_code == 303 and "/film/" in r.headers["location"]
    m = client.main.db.list_movies()
    assert m[0]["title"] == "Everest" and m[0]["year"] == 2015


def test_disc_order_becomes_bluray_edition(client):
    r = upload(client, "amazon_order_disc.eml")
    assert "1 neue Positionen, 1 direkt übernommen" in r.text   # Duschgel & Co. werden ignoriert
    m = client.main.db.list_movies()
    assert [x["title"] for x in m] == ["Suzume"]
    ed = client.main.db.get_movie(m[0]["id"])["editions"][0]
    assert ed["source"] == "bluray" and ed["video"] == "HD" and ed["price"] == 12.91
    assert ed["store_id"] == "B0CQJR41NS"


def test_import_page_without_mailbox(client):
    r = client.get("/import")
    assert "Noch kein Postfach eingerichtet" in r.text
    r = client.post("/import/abrufen")
    assert "Kein Postfach eingerichtet" in r.text


def test_disc_format_detection():
    from app.receipts import disc_format
    assert disc_format("Dune: Part Two [4K Ultra HD] Limited Steelbook")["source"] == "uhd"
    assert disc_format("Dune: Part Two [4K Ultra HD] Limited Steelbook")["steelbook"] is True
    assert disc_format("Willow [DVD]")["source"] == "dvd"
    assert disc_format("Game of Thrones - Die komplette 1. Staffel [Blu-ray]")["media"] == "tv"
    assert disc_format("L'OCCITANE Duschgel 250 ml") is None
    assert disc_format("HDMI-Kabel 4K 2m, Ultra HD") is None
    assert disc_format("Avatar [4K Ultra HD + Blu-ray]")["source"] == "uhd"


def test_cut_and_title_cleanup():
    from app.tmdb import clean_title, cut_in_title
    assert clean_title("Rock Of Ages (Extended Cut)") == "Rock Of Ages"
    assert cut_in_title("Rock Of Ages (Extended Cut)") == "Extended Cut"
    assert cut_in_title("Avatar (Extended Collector's Edition)") == "Extended Edition"
    assert cut_in_title("Kingdom of Heaven - Director's Cut [Blu-ray]") == "Director's Cut"
    assert cut_in_title("Steve Jobs [dt./OV]") is None


def test_bulk_accept_skips_items_without_match(client):
    upload(client, "amazon_everest.eml")
    iid = client.main.db.list_imports()[0]["id"]
    client.main.db.update_import(iid, tmdb_id=None)
    r = client.post("/import/sammel", data={"id": [iid], "aktion": "kauf"})
    assert "ohne Treffer übersprungen" in r.text
    assert client.main.db.list_movies(only_owned=False) == []


def test_relink_manual_movie_and_merge(client):
    db = client.main.db
    lone = db.add_movie({"title": "Rock Of Ages ( Cut)"})
    db.add_edition(lone, {"source": "amazon", "kind": "kauf", "price": 3.98, "note": "Rock Of Ages (Extended Cut)"})
    r = client.get(f"/film/{lone}")
    assert "Film auf TMDB suchen" in r.text
    r = client.get(f"/film/{lone}/zuordnen", params={"q": "Everest"})
    assert "Diesen Film zuordnen" in r.text
    r = client.post(f"/film/{lone}/zuordnen", data={"tmdb_id": 253412}, follow_redirects=False)
    assert r.headers["location"].endswith(f"/film/{lone}")
    assert db.get_movie(lone)["title"] == "Everest" and db.get_movie(lone)["tmdb_id"] == 253412
    # zweiter Eintrag desselben Films wird zusammengeführt
    dup = db.add_movie({"title": "Everest falsch"})
    db.add_edition(dup, {"source": "bluray", "kind": "kauf"})
    r = client.post(f"/film/{dup}/zuordnen", data={"tmdb_id": 253412}, follow_redirects=False)
    assert r.headers["location"].endswith(f"/film/{lone}")
    assert db.get_movie(dup) is None
    eds = db.get_movie(lone)["editions"]
    assert {e["source"] for e in eds} == {"amazon", "bluray"}
    assert [e["cut"] for e in eds if e["source"] == "amazon"] == ["Extended Cut"]
