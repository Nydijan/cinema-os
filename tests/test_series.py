"""Serien: Suche, Import von Staffelkäufen, eigene TMDB-IDs neben Filmen."""
import asyncio

from test_import import client, upload  # noqa: F401


def test_season_parsing():
    from app.tmdb import season_in_title, tv_queries
    assert season_in_title("The Boys - Staffel 2") == "2"
    assert season_in_title("Game of Thrones - Die komplette 1. Staffel [Blu-ray]") == "1"
    assert season_in_title("Staffel 1-3") == "1–3"
    assert season_in_title("Breaking Bad: Die komplette Serie") == "komplett"
    assert tv_queries("Dune: Der Wüstenplanet - Der TV-Mehrteiler")[0] == "Dune: Der Wüstenplanet"


def test_search_includes_series(client):
    r = client.get("/hinzufuegen", params={"q": "The Boys"}, headers={"HX-Request": "true"})
    assert "Serie</span> The Boys" in r.text and 'name="media" value="tv"' in r.text


def test_add_series_with_season_and_same_id_as_movie(client):
    db = client.main.db
    client.post("/hinzufuegen", data={"tmdb_id": "253412", "media": "movie", "source": "apple", "kind": "kauf"})
    client.post("/hinzufuegen", data={"tmdb_id": "253412", "media": "tv", "source": "amazon", "kind": "kauf",
                                      "season": "2"})
    items = {m["title"]: m for m in db.list_movies()}
    assert set(items) == {"Everest", "Everest Rescue"}
    show = db.get_movie(items["Everest Rescue"]["id"])
    assert show["media"] == "tv" and show["seasons"] == 4 and show["imdb_id"] == "tt1190634"
    assert show["editions"][0]["season"] == "2"
    assert [m["title"] for m in db.list_movies(media="tv")] == ["Everest Rescue"]
    stats = db.stats()
    assert stats["movies"] == 1 and stats["series"] == 1
    page = client.get(f"/film/{show['id']}").text
    assert "Serie · 4 Staffeln" in page and "Staffel 2" in page and 'name="season"' in page
    assert "themoviedb.org/tv/253412" in page
    grid = client.get("/sammlung", params={"art": "tv"}).text
    assert "Everest Rescue" in grid and ">Everest<" not in grid


def test_import_season_purchase(client):
    db, imp = client.main.db, client.main.importer
    iid = db.add_import({"provider": "amazon", "order_id": "D01-1", "raw_title": "The Boys - Staffel 2",
                         "title": "The Boys - Staffel 2", "kind": "kauf", "media": "tv", "source": "mail", "price": 19.99})
    assert asyncio.run(imp.match(iid)) is True          # eindeutige Serie → direkt übernommen
    show = db.list_movies(media="tv")[0]
    full = db.get_movie(show["id"])
    assert full["title"] == "The Boys" and full["editions"][0]["season"] == "2"
    assert full["editions"][0]["source"] == "amazon" and full["editions"][0]["price"] == 19.99


def test_pick_series_for_movie_queue_item(client):
    db, imp = client.main.db, client.main.importer
    iid = db.add_import({"provider": "amazon", "order_id": "D01-2", "raw_title": "Dune: Der Wüstenplanet - Der TV-Mehrteiler",
                         "title": "x", "kind": "offen", "media": "movie", "source": "mail"})
    r = client.post(f"/import/{iid}/uebernehmen", data={"tmdb_id": "76479", "media": "tv", "kind": "kauf"},
                    follow_redirects=False)
    assert r.status_code == 303
    assert db.list_movies(media="tv")[0]["title"] == "The Boys"


def test_relink_movie_to_series(client):
    db = client.main.db
    mid = db.add_movie({"title": "Dune Mehrteiler"})
    db.add_edition(mid, {"source": "amazon", "kind": "kauf", "note": "Dune - Staffel 1"})
    r = client.get(f"/film/{mid}/zuordnen", params={"q": "The Boys"})
    assert "Serie</span> The Boys" in r.text
    client.post(f"/film/{mid}/zuordnen", data={"tmdb_id": "76479", "media": "tv"})
    m = db.get_movie(mid)
    assert m["media"] == "tv" and m["editions"][0]["season"] == "1"


def test_omdb_ratings_on_movie_page(client, monkeypatch):
    import httpx
    from app import omdb
    client.main.settings.omdb_key = "k"
    calls = []

    def handler(request):
        calls.append(str(request.url))
        assert request.url.params["i"] == "tt1190634" and request.url.params["apikey"] == "k"
        return httpx.Response(200, json={"Response": "True", "imdbRating": "8.6", "imdbVotes": "700,000",
                                         "Ratings": [{"Source": "Rotten Tomatoes", "Value": "93%"},
                                                     {"Source": "Metacritic", "Value": "74/100"}]})
    real = httpx.AsyncClient
    monkeypatch.setattr(omdb.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    client.post("/hinzufuegen", data={"tmdb_id": "76479", "media": "tv", "source": "amazon", "kind": "kauf"})
    mid = client.main.db.list_movies()[0]["id"]
    page = client.get(f"/film/{mid}").text
    assert "IMDb</b> 8.6" in page and "Rotten Tomatoes</b> 93%" in page and "Metacritic</b> 74" in page
    client.get(f"/film/{mid}")
    assert len(calls) == 1                                    # gecacht
    sorted_ = client.get("/sammlung", params={"sort": "imdb"})
    assert sorted_.status_code == 200


def test_omdb_off_without_key(client):
    client.post("/hinzufuegen", data={"tmdb_id": "253412", "media": "movie", "source": "apple", "kind": "kauf"})
    mid = client.main.db.list_movies()[0]["id"]
    assert "class=\"ratings\"" not in client.get(f"/film/{mid}").text


def test_disc_api(client):
    db = client.main.db
    client.post("/hinzufuegen", data={"tmdb_id": "253412", "media": "movie", "source": "apple", "kind": "kauf"})
    r = client.get("/api/suche", params={"q": "Everest"}).json()
    assert r["results"][0]["tmdb_id"] == 253412 and r["results"][0]["owned_id"]
    items = [{"tmdb_id": 253412, "source": "dvd", "label": "Everest DVD"},
             {"tmdb_id": 76479, "media": "tv", "source": "dvd", "season": "2"},
             {"title": "Beast You!", "year": 1988, "source": "dvd", "note": "eingeschweißt"},
             {"source": "dvd"}]
    dry = client.post("/api/discs", json={"items": items, "dry_run": True}).json()
    assert [x["status"] for x in dry["results"]] == ["würde ergänzt", "würde neu angelegt", "würde neu angelegt", "fehler"]
    assert db.stats()["movies"] == 1
    res = client.post("/api/discs", json={"items": items}).json()
    assert res["counts"] == {"ergänzt": 1, "neu": 2, "fehler": 1}
    again = client.post("/api/discs", json={"items": items[:2]}).json()
    assert again["counts"] == {"schon vorhanden": 2}
    ev = db.get_movie(db.find_by_tmdb(253412))
    assert {e["source"] for e in ev["editions"]} == {"apple", "dvd"}
    coll = client.get("/api/sammlung", params={"q": "Boys"}).json()["results"][0]
    assert coll["media"] == "tv" and coll["editions"][0]["season"] == "2"
    prime = client.post("/api/discs", json={"items": [{"tmdb_id": 253412, "source": "amazon", "video": "4K",
        "link": "https://www.amazon.de/gp/video/detail/B0FV82GVDT?ref_=x"}]}).json()
    assert prime["counts"] == {"ergänzt": 1}
    ed = [e for e in db.get_movie(db.find_by_tmdb(253412))["editions"] if e["source"] == "amazon"][0]
    assert ed["video"] == "4K" and ed["deep_link"] == "https://app.primevideo.com/detail?asin=B0FV82GVDT"
    more = client.post("/api/discs", json={"items": [{"tmdb_id": 253412, "source": "amazon", "video": "SD",
        "hdr": "HDR10", "audio": "Dolby Digital 5.1"}]}).json()
    assert more["results"][0]["status"] == "Angaben ergänzt" and more["results"][0]["fields"] == ["audio", "hdr"]
    ed = [e for e in db.get_movie(db.find_by_tmdb(253412))["editions"] if e["source"] == "amazon"][0]
    assert ed["video"] == "4K" and ed["hdr"] == "HDR10" and ed["audio"] == "Dolby Digital 5.1"
    assert client.post("/api/discs", json={"items": []}).status_code == 400
    assert client.post("/api/discs", json={"items": [{}] * 101}).status_code == 400


def test_home_three_columns_and_sidebar(client):
    db = client.main.db
    for name in ("Formative Years", "Weihnachten", "Vierte"):
        client.post("/kategorien", data={"name": name, "on_home": "1"})
    tags = {t["name"]: t for t in db.tags()}
    assert tags["Formative Years"]["on_home"] == 1 and tags["Weihnachten"]["on_home"] == 1   # 2. und 3.
    assert tags["Vierte"]["on_home"] == 0                                                   # 4. nicht
    r = client.post(f"/kategorien/{tags['Vierte']['id']}", data={"name": "Vierte", "on_home": "1"})
    assert "höchstens 3" in r.text
    ids = []
    for i in range(9):
        mid = db.add_movie({"title": f"Film {i}"}); db.add_edition(mid, {"source": "dvd", "kind": "kauf"})
        db.toggle_tag(mid, tags["Alltime Favorite"]["id"]); ids.append(mid)
    page = client.get("/").text
    assert page.count('class="home-col"') == 3 and page.count('class="gallery"') == 3
    fav = page.split("Alltime Favorite</h2>")[1].split("</section>")[0]
    assert fav.count('class="poster') == 6 and "Alle 9 →" in fav
    assert 'class="nav-tags"' in page and "Vierte" in page.split('class="nav-tags"')[1].split("</div>")[0]
    coll = client.get("/sammlung", params={"kategorie": tags["Weihnachten"]["id"]}).text
    nav = coll.split('class="nav-tags"')[1].split("</div>")[0]
    assert f'kategorie={tags["Weihnachten"]["id"]}" style' in nav and 'class="on"' in nav


def test_season_field_is_saved(client):
    db = client.main.db
    mid = db.add_movie({"title": "Bad Banks", "media": "tv"})
    eid = db.add_edition(mid, {"source": "amazon", "note": "Staffel 1"})
    base = {"source": "amazon", "kind": "kauf", "note": "Staffel 1"}
    client.post(f"/film/{mid}/ausgabe/{eid}", data={**base, "season": " 1 "})
    assert db.get_movie(mid)["editions"][0]["season"] == "1"
    client.post(f"/film/{mid}/ausgabe/{eid}", data=base)              # Feld nicht mitgeschickt: bleibt
    assert db.get_movie(mid)["editions"][0]["season"] == "1"
    client.post(f"/film/{mid}/ausgabe/{eid}", data={**base, "season": ""})   # geleert
    assert db.get_movie(mid)["editions"][0]["season"] is None
    client.post(f"/film/{mid}/ausgabe", data={"source": "dvd", "season": "2", "trotzdem": "1"})
    assert db.get_movie(mid)["editions"][-1]["season"] == "2"


def test_fill_prices_only_empty(client):
    db = client.main.db
    mid = db.add_movie({"title": "Preisfilm"})
    a = db.add_edition(mid, {"source": "amazon", "kind": "kauf"})
    b = db.add_edition(mid, {"source": "dvd", "kind": "kauf", "price": 5.0, "purchase_date": "2020-01-01"})
    items = [{"id": a, "price": 9.99, "date": "2019-05-08", "order_id": "D01-1"}, {"id": b, "price": 1.0},
             {"id": 99999, "price": 1.0}, {"id": a, "price": "x"}]
    dry = client.post("/api/preise", json={"items": items, "dry_run": True}).json()
    assert dry["counts"] == {"würde ergänzt": 1, "hat schon einen Preis": 1, "fehler": 2} and dry["sum"] == 9.99
    assert db.get_edition(a)["price"] is None
    client.post("/api/preise", json={"items": items})
    e = db.get_edition(a)
    assert (e["price"], e["purchase_date"], e["order_id"]) == (9.99, "2019-05-08", "D01-1")
    assert db.get_edition(b)["price"] == 5.0
    assert client.post("/api/preise", json={"items": items}).json()["counts"]["hat schon einen Preis"] == 2
    imp = {"price": 9.99, "purchase_date": "2019-05-08", "order_id": "D01-1"}
    assert client.main.importer._fill_edition(mid, imp, "kauf", None, False) is True
    assert client.post("/api/preise", json={"items": []}).status_code == 400
    c = db.add_edition(mid, {"source": "uhd", "kind": "kauf"})
    lines = f"{c} 12.5 210306"
    import hashlib
    assert client.post("/api/preise", json={"lines": lines, "check": "falsch"}).status_code == 400
    ok = client.post("/api/preise", json={"lines": lines, "check": hashlib.sha256(lines.encode()).hexdigest()[:12]}).json()
    assert ok["counts"] == {"ergänzt": 1} and db.get_edition(c)["purchase_date"] == "2021-03-06"
