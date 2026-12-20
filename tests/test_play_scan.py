"""Abspielen über Home Assistant, Barcode-Scan, Regalfoto/Liste."""
import asyncio

import httpx
import pytest

from test_import import client, fake_tmdb, upload  # noqa: F401  (Fixture + Helfer)


@pytest.fixture()
def calls(client, monkeypatch):
    from app import ha
    log = []

    async def fake_call(domain, service, data, response=False, timeout=15):
        log.append((domain, service, data))
        if domain == "ai_task":
            return {"data": "1. Gladiator [Blu-ray]\n- Everest\nEverest\n"}
        return []

    async def fake_state(eid):
        return {"state": "off"}

    async def fake_states():
        return [{"entity_id": "media_player.wohnzimmer_apple_tv", "attributes": {"source_list": ["Prime Video", "TV"]}},
                {"entity_id": "remote.wohnzimmer_apple_tv", "attributes": {}},
                {"entity_id": "media_player.denon", "attributes": {"source_list": ["Apple TV", "UHD Blu-Ray", "DVD"]}},
                {"entity_id": "ai_task.claude_ai_task", "attributes": {"friendly_name": "Claude AI Task"}}]

    async def no_sleep(*a):
        return None

    monkeypatch.setattr(ha, "call", fake_call)
    monkeypatch.setattr(ha, "state", fake_state)
    monkeypatch.setattr(ha, "states", fake_states)
    from app import player
    monkeypatch.setattr(player.asyncio, "sleep", no_sleep)
    return log


def setup_player(client):
    r = client.post("/einstellungen/wiedergabe", data={
        "apple_media": "media_player.wohnzimmer_apple_tv", "apple_remote": "remote.wohnzimmer_apple_tv",
        "avr": "media_player.denon", "avr_input_apple": "Apple TV", "avr_input_disc": "UHD Blu-Ray",
        "prime_select": "1", "wake_wait": "6"})
    assert r.status_code == 200


def run_tasks():
    async def drain():
        await asyncio.sleep(0)
    return drain


def test_settings_suggests_devices(client, calls):
    page = client.get("/einstellungen").text
    assert 'value="media_player.wohnzimmer_apple_tv" selected' in page
    assert 'value="remote.wohnzimmer_apple_tv" selected' in page
    assert "<option selected>UHD Blu-Ray</option>" in page
    assert 'value="ai_task.claude_ai_task" selected' in page


def test_play_prime_sequence(client, calls):
    from app import player
    setup_player(client)
    db = client.main.db
    mid = db.add_movie({"title": "Everest", "year": 2015})
    eid = db.add_edition(mid, {"source": "amazon", "kind": "kauf", "store_id": "B0CLY5W6QK"})
    movie = db.get_movie(mid)
    cfg = player.load(db)
    link = asyncio.run(player.resolve(db, movie, movie["editions"][0]))
    assert link == "https://app.primevideo.com/detail?asin=B0CLY5W6QK"
    asyncio.run(player._run(cfg, link, prime=True))
    steps = [(d, s) for d, s, _ in calls]
    assert steps == [("media_player", "turn_on"), ("media_player", "select_source"),
                     ("media_player", "play_media"), ("remote", "send_command")]
    assert calls[2][2]["media_content_id"] == link and calls[3][2]["command"] == "select"
    r = client.post(f"/ausgabe/{eid}/abspielen")
    assert "Wird gestartet" in r.text


def test_play_apple_resolves_link_via_store_id(client, calls, monkeypatch):
    from app import player
    setup_player(client)
    db = client.main.db
    mid = db.add_movie({"title": "Asteroid City", "year": 2023})
    db.add_edition(mid, {"source": "apple", "kind": "kauf", "store_id": "1691416888"})

    def apple(request):
        if "/movie/id1691416888" in request.url.path:
            return httpx.Response(302, headers={"location": "https://tv.apple.com/de/movie/asteroid-city/umc.cmc.7dsoed1ht1lpwfcp4wu90fmyj"})
        return httpx.Response(404)
    real = httpx.AsyncClient
    monkeypatch.setattr(player.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(apple), **kw))
    movie = db.get_movie(mid)
    link = asyncio.run(player.resolve(db, movie, movie["editions"][0]))
    assert link.endswith("umc.cmc.7dsoed1ht1lpwfcp4wu90fmyj")
    assert db.get_movie(mid)["editions"][0]["deep_link"] == link      # gemerkt


def test_play_disc_switches_receiver(client, calls):
    setup_player(client)
    db = client.main.db
    mid = db.add_movie({"title": "Suzume"})
    db.add_edition(mid, {"source": "bluray", "kind": "kauf"})
    page = client.get(f"/film/{mid}").text
    assert "Disc starten" in page
    r = client.post(f"/film/{mid}/abspielen")
    assert "Disc einlegen" in r.text
    assert ("media_player", "select_source", {"entity_id": "media_player.denon", "source": "UHD Blu-Ray"}) in calls


def test_play_without_setup_and_rentals(client, calls):
    db = client.main.db
    mid = db.add_movie({"title": "Der Mandant"})
    db.add_edition(mid, {"source": "apple", "kind": "leihe"})
    assert "Abspielen" not in client.get(f"/film/{mid}").text.split("Version")[0]
    assert "Keine abspielbare Version" in client.post(f"/film/{mid}/abspielen").text
    mid2 = db.add_movie({"title": "X"})
    db.add_edition(mid2, {"source": "amazon", "kind": "kauf", "store_id": "B0CLY5W6QK"})
    assert "Wird gestartet" in client.post(f"/film/{mid2}/abspielen").text   # Geräte vorgeschlagen


def test_scan_flow(client, calls, monkeypatch):
    from app import scan
    async def fake_lookup(ean, token=""):
        return {"title": "Everest [Blu-ray]", "via": "UPCitemdb"}
    monkeypatch.setattr(scan, "lookup", fake_lookup)
    assert "Kein gültiger Barcode" in client.get("/scannen/ergebnis", params={"ean": "4010232056109"}).text
    r = client.get("/scannen/ergebnis", params={"ean": "4010232056108"})
    assert "Everest [Blu-ray]" in r.text and 'value="movie:253412"' in r.text and 'value="bluray" checked' in r.text
    r = client.post("/scannen/speichern", data={"ean": "4010232056108", "tmdb_id": "movie:253412", "source": "bluray",
                                               "raw": "Everest [Blu-ray]"})
    assert "als Blu-ray hinzugefügt" in r.text
    ed = client.main.db.get_movie(client.main.db.list_movies()[0]["id"])["editions"][0]
    assert ed["ean"] == "4010232056108" and ed["source"] == "bluray"
    r = client.get("/scannen/ergebnis", params={"ean": "4010232056108"})
    assert "Schon in der Sammlung" in r.text


def test_scan_box(client, calls, monkeypatch):
    from app import scan
    async def fake_lookup(ean, token=""):
        return {"title": "Zurück in die Zukunft - Trilogie [Blu-ray]", "via": "UPCitemdb"}
    monkeypatch.setattr(scan, "lookup", fake_lookup)
    r = client.get("/scannen/ergebnis", params={"ean": "5050582802368"})
    assert "Box anlegen" in r.text
    r = client.post("/scannen/speichern", data={"ean": "5050582802368", "source": "bluray", "box": "1",
                                               "raw": "Zurück in die Zukunft - Trilogie [Blu-ray]"})
    assert r.headers["HX-Redirect"].endswith("/aufteilen")


def test_ean_check():
    from app.scan import guess_format, product_query, valid_ean
    assert valid_ean("4010232056108") == "4010232056108"
    assert valid_ean("4010232056109") is None
    assert valid_ean("036000291452") == "0036000291452"
    assert guess_format("Dune 4K Ultra HD")["source"] == "uhd"
    assert guess_format("Legende [blu-ray]")["source"] == "bluray"
    assert product_query("Legende [blu-ray]") == "Legende"


def test_shelf_photo_and_list(client, calls):
    r = client.post("/import/foto", files=[("files", ("regal.jpg", b"\xff\xd8fakejpeg", "image/jpeg"))])
    assert r.status_code == 200
    assert "Gladiator [Blu-ray]\nEverest</textarea>" in r.text and "2 Titel erkannt" in r.text
    ai = [c for c in calls if c[0] == "ai_task"][0][2]
    assert ai["entity_id"] == "ai_task.claude_ai_task"
    assert ai["attachments"][0]["media_content_id"].startswith("media-source://media_source/local/cinema_os/")
    r = client.post("/import/liste", data={"text": "Everest\nAsteroid City\nGladiator", "source": "uhd"})
    assert "3 Titel eingelesen" in r.text
    titles = {m["title"]: client.main.db.get_movie(m["id"]) for m in client.main.db.list_movies()}
    assert titles["Asteroid City"]["editions"][0]["source"] == "uhd"
    r = client.post("/import/liste", data={"text": "Everest", "source": "uhd"})
    assert "schon bekannt" in r.text


def test_list_does_not_duplicate_existing_disc(client, calls):
    upload(client, "amazon_order_disc.eml")                       # Suzume als Blu-ray
    client.post("/import/liste", data={"text": "Suzume", "source": "bluray"})
    m = client.main.db.list_movies()
    assert len(m) == 1 and len(client.main.db.get_movie(m[0]["id"])["editions"]) == 1


def test_best_edition_prefers_streaming():
    from app.player import best_edition
    m = {"editions": [{"id": 1, "source": "uhd", "kind": "kauf", "video": "4K"},
                      {"id": 2, "source": "amazon", "kind": "kauf", "video": None},
                      {"id": 3, "source": "apple", "kind": "leihe", "video": "4K"}]}
    assert best_edition(m)["id"] == 2
    m["editions"].append({"id": 4, "source": "apple", "kind": "kauf", "video": "4K"})
    assert best_edition(m)["id"] == 4


def test_normalize_link():
    from app.player import normalize_link as n
    assert n("https://tv.apple.com/de/movie/horst/umc.cmc.abc123?action=play") == "https://tv.apple.com/de/movie/horst/umc.cmc.abc123"
    assert n("https://www.amazon.de/gp/video/detail/B0CLY5W6QK/ref=atv_dp") == "https://app.primevideo.com/detail?asin=B0CLY5W6QK"
    assert n("https://www.primevideo.com/detail/0ABCDEFGH/") == ""          # keine gültige ASIN
    assert n("b0cly5w6qk") == "https://app.primevideo.com/detail?asin=B0CLY5W6QK"
    assert n("https://itunes.apple.com/de/movie/x/id1691416888?uo=4") == "https://itunes.apple.com/de/movie/x/id1691416888"
    assert n("javascript:alert(1)") == "" and n("https://example.com/x") == ""


def test_edit_form_saves_link(client, calls):
    db = client.main.db
    mid = db.add_movie({"title": "Horst"})
    eid = db.add_edition(mid, {"source": "apple", "kind": "kauf"})
    assert 'name="deep_link"' in client.get(f"/film/{mid}").text
    client.post(f"/film/{mid}/ausgabe/{eid}", data={"source": "apple", "kind": "kauf",
                "deep_link": "https://tv.apple.com/de/movie/horst/umc.cmc.abc123?x=1"})
    assert db.get_movie(mid)["editions"][0]["deep_link"] == "https://tv.apple.com/de/movie/horst/umc.cmc.abc123"


JW = {"data": {"popularTitles": {"edges": [
    {"node": {"objectType": "MOVIE", "content": {"title": "Horst Schlämmer sucht das Glück", "originalReleaseYear": 2026,
                                                 "externalIds": {"tmdbId": "555"}},
              "offers": [{"monetizationType": "BUY", "package": {"technicalName": "itunes"},
                          "standardWebURL": "https://tv.apple.com/de/movie/horst-schlammer/umc.cmc.zzz111?at=x"},
                         {"monetizationType": "BUY", "package": {"technicalName": "amazon"},
                          "standardWebURL": "https://www.amazon.de/gp/video/detail/B0DEADBEEF/ref=x"}]}}]}}}


def fake_sources(fail_jw=False):
    def handler(request):
        if request.url.host == "apis.justwatch.com":
            return httpx.Response(500) if fail_jw else httpx.Response(200, json=JW)
        if request.url.host == "uts-api.itunes.apple.com":
            return httpx.Response(200, json={"data": {"canvas": {"shelves": [{"items": [
                {"id": "umc.cmc.cat222", "type": "Movie", "title": "Horst Schlämmer sucht das Glück",
                 "url": "https://tv.apple.com/de/movie/horst/umc.cmc.cat222", "releaseDate": 1785000000000}]}]}}})
        if request.url.path == "/search":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(404)
    return handler


def patch_http(monkeypatch, handler):
    from app import player
    real = httpx.AsyncClient
    monkeypatch.setattr(player.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))


def test_manual_apple_film_found_via_justwatch(client, calls, monkeypatch):
    from app import player
    patch_http(monkeypatch, fake_sources())
    db = client.main.db
    mid = db.add_movie({"title": "Horst Schlämmer sucht das Glück", "year": 2026, "tmdb_id": 555})
    db.add_edition(mid, {"source": "apple", "kind": "kauf"})
    db.add_edition(mid, {"source": "amazon", "kind": "kauf"})
    movie = db.get_movie(mid)
    apple = next(e for e in movie["editions"] if e["source"] == "apple")
    amazon = next(e for e in movie["editions"] if e["source"] == "amazon")
    assert asyncio.run(player.resolve(db, movie, apple)) == "https://tv.apple.com/de/movie/horst-schlammer/umc.cmc.zzz111"
    assert asyncio.run(player.resolve(db, movie, amazon)) == "https://app.primevideo.com/detail?asin=B0DEADBEEF"
    assert {e["deep_link"] for e in db.get_movie(mid)["editions"]} == {
        "https://tv.apple.com/de/movie/horst-schlammer/umc.cmc.zzz111", "https://app.primevideo.com/detail?asin=B0DEADBEEF"}


def test_apple_catalog_when_justwatch_down(client, calls, monkeypatch):
    from app import player
    patch_http(monkeypatch, fake_sources(fail_jw=True))
    db = client.main.db
    mid = db.add_movie({"title": "Horst Schlämmer sucht das Glück", "year": 2026})
    db.add_edition(mid, {"source": "apple", "kind": "kauf"})
    movie = db.get_movie(mid)
    assert asyncio.run(player.resolve(db, movie, movie["editions"][0])) == "https://tv.apple.com/de/movie/horst/umc.cmc.cat222"


def test_link_test_page(client, monkeypatch):
    import app.linkfinder as lf
    real = httpx.AsyncClient
    monkeypatch.setattr("httpx.AsyncClient", lambda **kw: real(transport=httpx.MockTransport(fake_sources(fail_jw=True)), **kw))
    r = client.get("/einstellungen/linktest", params={"q": "Horst Schlämmer sucht das Glück", "quelle": "apple"})
    assert "JustWatch" in r.text and "Fehler" in r.text and "umc.cmc.cat222" in r.text and "startbar" in r.text
