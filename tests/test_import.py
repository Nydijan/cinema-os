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
SHOWS = {"The Boys": (76479, 2019), "Everest Rescue": (253412, 2017)}   # gleiche ID wie der Film Everest!


DRAGONS = [(10191, "Drachenzähmen leicht gemacht", 2010), (82702, "Drachenzähmen leicht gemacht 2", 2014),
           (166428, "Drachenzähmen leicht gemacht 3: Die geheime Welt", 2019)]
for _i, _t, _y in DRAGONS:
    BY_ID[_i] = (_t, _y)


def fake_tmdb(request: httpx.Request) -> httpx.Response:
    p = request.url.path
    if p.endswith("/search/collection"):
        q = request.url.params["query"].lower()
        hits = [{"id": 89137, "name": "Drachenzähmen leicht gemacht Filmreihe", "poster_path": None}] if "drachen" in q else []
        return httpx.Response(200, json={"results": hits})
    if p.endswith("/collection/89137"):
        return httpx.Response(200, json={"id": 89137, "name": "Drachenzähmen leicht gemacht Filmreihe", "parts": [
            {"id": i, "title": t, "release_date": f"{y}-03-01", "poster_path": None} for i, t, y in reversed(DRAGONS)]})
    if p.endswith("/search/movie"):
        q = request.url.params["query"].lower()
        hits = [{"id": i, "title": t, "original_title": t, "release_date": f"{y}-01-01", "overview": "",
                 "poster_path": "/p.jpg"} for t, (i, y) in MOVIES.items() if q in t.lower() or t.lower() in q]
        if q == "everest":   # zweiter, älterer Everest-Film → Jahr entscheidet nicht, Belege ohne Jahr
            hits.append({"id": 9999, "title": "Everest", "original_title": "Everest", "release_date": "1998-01-01",
                         "overview": "", "poster_path": None})
        return httpx.Response(200, json={"results": hits})
    if p.endswith("/search/tv"):
        q = request.url.params["query"].lower()
        hits = [{"id": i, "name": t, "original_name": t, "first_air_date": f"{y}-01-01", "overview": "", "poster_path": None}
                for t, (i, y) in SHOWS.items() if q in t.lower()]
        return httpx.Response(200, json={"results": hits})
    if "/tv/" in p:
        tid = int(p.split("/tv/")[1].split("/")[0])
        name = next((t for t, (i, y) in SHOWS.items() if i == tid), None)
        if name:
            return httpx.Response(200, json={"id": tid, "name": name, "original_name": name, "first_air_date": "2019-07-26",
                                             "number_of_seasons": 4, "number_of_episodes": 32, "genres": [],
                                             "created_by": [{"name": "Eric Kripke"}], "credits": {}, "videos": {},
                                             "external_ids": {"imdb_id": "tt1190634"}, "episode_run_time": [60]})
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
    monkeypatch.setenv("CINEMA_MEDIA", str(tmp_path / "media"))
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
    assert "Auf TMDB suchen" in r.text
    r = client.get(f"/film/{lone}/zuordnen", params={"q": "Everest"})
    assert ">Zuordnen<" in r.text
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


def test_box_detection_and_query():
    from app.tmdb import box_query, is_box
    assert is_box("Drachenzähmen leicht gemacht - Das 3er Film-Boxset")
    assert box_query("Drachenzähmen leicht gemacht - Das 3er Film-Boxset") == "Drachenzähmen leicht gemacht"
    assert box_query("Zurück In Die Zukunft - 25th Anniversary Trilogie [blu-ray]") == "Zurück In Die Zukunft"
    assert box_query("Die Hard 1-5 Collection") == "Die Hard"
    for single in ["Steve Jobs [dt./OV]", "2001: Odyssee im Weltraum", "Blade Runner 2049", "Ocean's Eleven"]:
        assert not is_box(single), single


def test_split_box_into_movies(client):
    db = client.main.db
    box = db.add_movie({"title": "Drachenzähmen leicht gemacht - Das 3er Film-Boxset"})
    db.add_edition(box, {"source": "amazon", "kind": "kauf", "price": 9.99, "purchase_date": "2025-06-13"})
    fav = next(t["id"] for t in db.tags() if t["on_home"]); db.toggle_tag(box, fav)
    page = client.get(f"/film/{box}")
    assert "In Einzelfilme aufteilen" in page.text
    page = client.get(f"/film/{box}/aufteilen")
    assert page.text.count('name="tmdb_id"') >= 3 and "Drachenzähmen leicht gemacht 3" in page.text
    assert page.text.index("leicht gemacht 2") < page.text.index("leicht gemacht 3")   # nach Jahr sortiert
    r = client.post(f"/film/{box}/aufteilen", data={"tmdb_id": [i for i, _, _ in DRAGONS],
                                                     "box_name": "Drachenzähmen leicht gemacht - Das 3er Film-Boxset"})
    assert r.status_code == 200
    assert db.get_movie(box) is None
    movies = db.list_movies()
    assert len(movies) == 3
    prices = []
    for m in movies:
        full = db.get_movie(m["id"])
        ed = full["editions"][0]
        prices.append(ed["price"])
        assert ed["source"] == "amazon" and ed["purchase_date"] == "2025-06-13" and "Teil von" in ed["note"]
        assert fav in full["tag_ids"]
    assert prices == [3.33, 3.33, 3.33]


def test_box_in_import_queue(client, tmp_path):
    raw = (FIX / "amazon_order_disc.eml").read_bytes().replace(
        b"Suzume - The Movie - [Blu-ray]", b"Drachenz=C3=A4hmen - Trilogie [Blu-ray]")
    from app.receipts import parse_message
    mid, items = parse_message(raw)
    assert items and "Trilogie" in items[0]["raw_title"]
    import asyncio
    asyncio.run(client.main.importer.ingest(raw.replace(b"Message-ID: <", b"Message-ID: <box-"), "upload"))
    q = client.main.db.list_imports()
    assert len(q) == 1 and "Box" in q[0]["note"] and not q[0]["tmdb_id"]
    page = client.get("/import")
    assert "Box übernehmen" in page.text
    r = client.post(f"/import/{q[0]['id']}/box", data={"kind": "kauf"}, follow_redirects=False)
    assert r.headers["location"].endswith("/aufteilen")


def test_amazon_video_new_format(client):
    from app.receipts import parse_message
    _, [item] = parse_message((FIX / "amazon_video_film.eml").read_bytes())
    assert (item["title"], item["order_id"], item["price"], item["purchase_date"], item["store_id"], item["kind"]) == (
        "Everest", "D01-0000000-0000001", 2.99, "2026-12-23", "B000000001", "offen")


def test_amazon_episodes_fill_existing_season(client):
    import asyncio
    from app import main
    movie = main.db.add_movie({"tmdb_id": 76479, "media": "tv", "title": "The Boys", "year": 2019})
    main.db.add_edition(movie, {"source": "amazon", "kind": "kauf", "season": "4"})
    for n in (1, 2):
        asyncio.run(main.importer.ingest((FIX / f"amazon_video_folge{n}.eml").read_bytes()))
    for imp in main.db.list_imports("pending"):
        asyncio.run(main.importer.accept(imp["id"], kind="kauf"))
    [edition] = main.db.get_movie(movie)["editions"]
    assert (edition["price"], edition["purchase_date"], edition["order_id"]) == (5.98, "2026-12-23", edition["order_id"])
    assert edition["order_id"].startswith("D01-0000000-000001")


def test_version_strings_match():
    root = Path(__file__).resolve().parents[1] / "cinema_os"
    shown = (root / "app" / "__init__.py").read_text().split('"')[1]
    assert f'version: "{shown}"' in (root / "config.yaml").read_text()
