"""Sammlungswert mit Schätzpreisen, Quellen-Zeile, Gesehen-Zähler."""
import asyncio

from test_app import client  # noqa: F401  (Fixture)
from test_kino import kino  # noqa: F401  (Fixture)


def seed(c):
    db = c.main.db
    m = db.add_movie({"title": "Film A", "runtime": 100})
    return db, m, db.add_edition(m, {"source": "dvd"}), db.add_edition(m, {"source": "apple", "price": 9.99})


def test_value_uses_estimates_only_without_price(client):  # noqa: F811
    db, m, disc, apple = seed(client)
    r = client.post("/api/schaetzpreise", json={"items": [
        {"edition_id": disc, "price": 7.99, "source": "recherche"}, {"edition_id": apple, "price": 100},
        {"edition_id": 9999, "price": 1}, {"edition_id": disc, "price": "x"}]})
    assert r.json()["gesetzt"] == 2 and len(r.json()["fehler"]) == 2
    s = db.stats()
    assert (s["value"], s["value_estimated"], s["value_total"]) == (9.99, 7.99, 17.98)
    assert (s["est_researched"], s["est_guideline"]) == (1, 0)
    client.post(f"/film/{m}/ausgabe/{disc}", data={"source": "dvd", "kind": "kauf", "note": "x"})
    assert db.stats()["value_estimated"] == 7.99                       # Bearbeiten behält den Schätzwert
    home = client.get("/").text
    assert "Sammlungswert" in home and "≈ 18 €" in home and "source=dvd" in home
    assert "davon geschätzt" in client.get("/einstellungen").text


def test_view_counter(client):  # noqa: F811
    db, m, *_ = seed(client)
    count = lambda: db.get_movie(m)["watch_count"]
    db.toggle_watched(m)
    assert count() == 1                                                # „Gesehen“ zählt einmal
    client.post(f"/film/{m}/gesehen", data={"wann": "plus"})
    assert count() == 2 and "2×" in client.get(f"/film/{m}").text
    db.watched_today(m)                                                # am selben Tag nicht doppelt
    assert count() == 2
    for _ in range(3):
        client.post(f"/film/{m}/gesehen", data={"wann": "minus"})
    assert count() == 0 and not db.get_movie(m)["watched"]


def test_cinema_mode_counts_finished_film(kino):  # noqa: F811
    async def go():
        await kino.auf()
        kino.haus.tv("playing"); await kino.lauf(100 * 60 * .5, 5)
        await kino.stop()
        assert kino.dbx.get_movie(kino.film["id"])["watch_count"] == 0   # halb gesehen zählt nicht
        await kino.auf()
        kino.haus.tv("playing"); await kino.lauf(100 * 60 * .85, 5)
        await kino.stop()
        assert kino.dbx.get_movie(kino.film["id"])["watch_count"] == 1
    asyncio.run(go())


def test_4k_tile_and_filter(client):  # noqa: F811
    db, m, disc, apple = seed(client)
    a = db.add_movie({"title": "Scharf", "runtime": 100})
    db.add_edition(a, {"source": "apple", "video": "4K"})
    db.add_edition(a, {"source": "dvd", "video": "SD"})
    leihe = db.add_movie({"title": "Nur geliehen", "runtime": 100})
    db.add_edition(leihe, {"source": "apple", "video": "4K", "kind": "leihe"})
    names = lambda **k: [x["title"] for x in db.list_movies(bild="4k", **k)]  # noqa: E731
    assert names() == ["Scharf"] and len(names()) == db.stats()["uhd"]
    assert names(source="apple") == ["Scharf"] and names(source="dvd") == []
    home = client.get("/").text
    assert "/sammlung?bild=4k" in home and "/sammlung?source=apple" in home and "/sammlung?source=dvd" in home
    page = client.get("/sammlung?bild=4k").text
    assert "Scharf" in page and "Film A" not in page
