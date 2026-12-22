"""Sammlungscheck, Wunschliste, Dubletten."""
import json

import httpx

from test_app import client  # noqa: F401


def part(i, date, title=None):
    return {"tmdb_id": i, "title": title or f"Teil {i}", "year": int(date[:4]) if date else None, "date": date,
            "released": bool(date) and date < "2026", "poster_path": f"/p{i}.jpg"}


def reihe(db, cid=50, parts=()):
    rid = db.ensure_tmdb_reihe(cid, "Testreihe")
    db.set_reihe_tmdb(rid, {"name": "Testreihe", "parts": list(parts)})
    return rid


def film(db, tmdb_id, *eds, coll=50, title=None):
    m = db.add_movie({"title": title or f"Teil {tmdb_id}", "tmdb_id": tmdb_id, "collection_id": coll, "year": 2000 + tmdb_id % 20})
    for e in eds:
        db.add_edition(m, e)
    return m


def test_check_counts_only_released_and_owned(client):
    db = client.main.db
    reihe(db, parts=[part(i, f"200{i}-01-01") for i in range(1, 6)] + [part(6, "2099-05-01"), part(7, None)])
    for i in (1, 2, 3, 4):
        film(db, i, {"source": "apple", "video": "HD"})
    film(db, 5, {"source": "amazon", "kind": "leihe"})
    [x] = db.check()["eins"]
    assert (x["have"], x["soll"]) == (4, 5) and [p["tmdb_id"] for p in x["teile"]] == [5] and x["teile"][0]["geliehen"]
    db.add_edition(db.find_by_tmdb(1), {"source": "bluray"})                  # zweiter Kauf ändert die Quote nicht
    c = db.check()
    assert c["eins"][0]["have"] == 4 and not c["mehr"]
    assert [p["tmdb_id"] for p in c["angekuendigt"][0]["teile"]] == [6] and [p["tmdb_id"] for p in c["unklar"][0]["teile"]] == [7]
    page = client.get("/check").text
    assert "4 von 5" in page and "nur geliehen" in page and "01.05.2099" in page
    # ausblenden und zurückholen
    r = client.post("/check/ausblenden", data={"art": "teil", "ref": 5, "titel": "Teil 5"}, headers={"HX-Request": "true"})
    assert r.text == "" and not db.check()["eins"] and db.check()["voll"] == 1
    assert "Wieder zeigen" in client.get("/check").text
    client.post("/check/ausblenden", data={"art": "teil", "ref": 5, "zurueck": "1"})
    assert db.check()["eins"]
    client.post("/check/ausblenden", data={"art": "reihe", "ref": 50, "titel": "Testreihe"})
    c = db.check()
    assert not c["eins"] and not c["angekuendigt"] and c["voll"] == 0


def test_wish_is_settled_only_by_matching_purchase(client):
    db = client.main.db
    before = db.stats()
    client.post("/wunschliste", data={"tmdb_id": 900, "titel": "Wunschfilm", "jahr": "2001", "format": "4k"})
    assert db.stats() == before and db.check()["voll"] == 0                     # Wünsche sind kein Besitz
    page = client.get("/wunschliste").text
    assert "Wunschfilm" in page and "justwatch" in page
    m = film(db, 900, {"source": "amazon", "video": "HD"}, {"source": "apple", "video": "4K", "kind": "leihe"}, coll=None)
    client.main.changed()
    assert len(db.wishes()) == 1                                                # HD-Kauf und 4K-Leihe reichen nicht
    client.post(f"/film/{m}/ausgabe", data={"source": "uhd", "video": "4K"})
    assert not db.wishes() and db.wishes(done=True)[0]["done_edition"] == "uhd|4K"
    assert "Erfüllt · 1" in client.get("/wunschliste").text
    # schon vorhandene Fassung lässt sich nicht wünschen, eine bessere schon
    r = client.post("/wunschliste", data={"tmdb_id": 900, "titel": "X", "format": "4k"}, headers={"HX-Request": "true"})
    assert "hast du schon" in r.text and not db.wishes()
    film(db, 901, {"source": "dvd", "video": "SD"}, coll=None)
    client.post("/wunschliste", data={"tmdb_id": 901, "titel": "Y", "format": "4k"})
    [w] = db.wishes()
    client.post(f"/wunschliste/{w['id']}", data={"format": "disc"})             # DVD erfüllt „Auf Disc“ bereits
    assert db.wishes()[0]["format"] == "4k"
    client.post(f"/wunschliste/{w['id']}", data={"format": "uhd"})
    assert db.wishes()[0]["format"] == "uhd"
    client.post("/wunschliste", data={"tmdb_id": 901, "titel": "Y", "format": "4k"})
    assert len(db.wishes()) == 1                                                # kein doppelter Wunsch
    client.post(f"/wunschliste/{w['id']}/loeschen")
    assert not db.wishes()
    # Film- und Serien-ID dürfen gleich sein
    client.post("/wunschliste", data={"tmdb_id": 900, "media": "tv", "titel": "Serie"})
    assert db.wishes()[0]["media"] == "tv"


def test_duplicate_warning_and_second_copy(client):
    db = client.main.db
    m = film(db, 70, {"source": "bluray", "video": "HD"}, coll=None, title="Doppelfilm")
    n = lambda: len(db.get_movie(m)["editions"])
    r = client.post(f"/film/{m}/ausgabe", data={"source": "bluray", "video": "HD", "note": "Neu <b>"})
    assert "Schon vorhanden" in r.text and "Neu &lt;b&gt;" in r.text and n() == 1
    client.post(f"/film/{m}/ausgabe", data={"source": "bluray", "video": "HD", "steelbook": "1"})   # andere Ausgabe
    client.post(f"/film/{m}/ausgabe", data={"source": "dvd", "video": "SD"})
    client.post(f"/film/{m}/ausgabe", data={"source": "bluray", "kind": "leihe"})
    assert n() == 4 and not db.duplicates()
    client.main.tmdb = None
    r = client.post("/hinzufuegen", data={"tmdb_id": "70", "source": "bluray", "title": "Doppelfilm"})
    assert "Schon vorhanden" in r.text and n() == 4
    client.post(f"/film/{m}/ausgabe", data={"source": "bluray", "video": "HD", "trotzdem": "1"})
    assert n() == 5 and [d["id"] for d in db.duplicates()] == [m] and len(db.duplicates()[0]["editions"]) == 2
    assert "Mögliche Dubletten · 1" in client.get("/check").text
    client.post("/check/ausblenden", data={"art": "doppelt", "ref": m, "titel": "Doppelfilm"})
    assert not db.duplicates()


def test_scan_warns_about_same_disc(client):
    from app.tmdb import TMDB
    d = {"id": 71, "title": "Scanfilm", "release_date": "2001-01-01"}
    client.main.tmdb = TMDB("t", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=d)))
    db = client.main.db
    m = film(db, 71, {"source": "bluray", "video": "HD"}, coll=None, title="Scanfilm")
    f = {"ean": "4010232070142", "tmdb_id": "movie:71", "source": "bluray", "raw": ""}
    if not client.main.scan.valid_ean(f["ean"]):
        f["ean"] = next(str(x) for x in range(4010232070140, 4010232070150) if client.main.scan.valid_ean(str(x)))
    r = client.post("/scannen/speichern", data=f)
    assert "hast du schon" in r.text and len(db.get_movie(m)["editions"]) == 1
    client.post("/scannen/speichern", data={**f, "trotzdem": "1"})
    assert len(db.get_movie(m)["editions"]) == 2


def test_backup_with_wishes(client, tmp_path):
    from app.db import Database
    db = client.main.db
    film(db, 1, {"source": "dvd"})
    m = film(db, 2, {"source": "dvd"}, {"source": "dvd"}, coll=None)
    db.add_wish({"tmdb_id": 3, "title": "Drei"}, "uhd"); db.add_wish({"tmdb_id": 4, "title": "Vier"})
    film(db, 4, {"source": "apple"}, coll=None); db.settle_wishes()
    db.dismiss("doppelt", m, "Zwei"); db.dismiss("teil", 77, "Weg")
    data = json.loads(json.dumps(db.export()))
    new = Database(tmp_path / "n" / "n.db")
    new.add_movie({"title": "verschiebt die IDs"})
    for _ in range(2):
        new.import_data(data)
        assert [w["title"] for w in new.wishes()] == ["Drei"] and [w["title"] for w in new.wishes(done=True)] == ["Vier"]
        assert new.wishes()[0]["format"] == "uhd" and len(new.dismissed()) == 2 and not new.duplicates()


def test_upgrades(client):
    db = client.main.db
    p = db.profiles()[0]["id"]
    a, b, c = film(db, 1, {"source": "dvd"}, coll=None), film(db, 2, {"source": "dvd"}, {"source": "apple", "video": "HD"}, coll=None), film(db, 3, {"source": "dvd"}, coll=None)
    db.set_stars(p, a, 9); db.set_stars(p, b, 10); db.set_stars(p, c, 5)
    assert [u["id"] for u in db.upgrades()] == [a] and "In 4K wünschen" in client.get("/check").text
    assert "In 4K wünschen" in client.get(f"/film/{a}").text
