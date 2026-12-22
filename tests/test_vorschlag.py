"""Vorschläge: harte Filter, gleiche Ausgabe, Geschmack, zu zweit, Lockern, Schlagwörter."""
import asyncio

import httpx

from test_app import client  # noqa: F401
from test_profiles import A, duo, switch  # noqa: F401


def mk(c, title, runtime=100, genres=("Drama",), words=(), eds=({"source": "apple", "video": "HD"},), **kw):
    db = c.main.db
    mk.n = getattr(mk, "n", 5000) + 1
    mid = db.add_movie({"title": title, "tmdb_id": mk.n, "runtime": runtime, "genres": list(genres), "keywords": list(words),
                        "rating": 7, **kw})
    for e in eds:
        db.add_edition(mid, e)
    return mid


def ask(c, *ids, skip=(), **q):
    from app import vorschlag
    db = c.main.db
    with db.as_profile(*ids):
        tags = db.tags()
        return vorschlag.suggest(db.pool(), tags, vorschlag.clean(q, tags), set(skip))


def titles(r):
    return {x["m"]["title"] for x in r["filme"]}


def test_hard_filters(duo):
    c = duo
    mk(c, "Kurz", 95); mk(c, "Genau", 120); mk(c, "Lang", 129); mk(c, "Unbekannt", None)
    mk(c, "Leihe", 90, eds=({"source": "apple", "kind": "leihe"},))
    assert titles(ask(c, c.a, zeit="120")) == {"Kurz", "Genau"}
    # HD-Stream plus 4K-Disc ist kein 4K-Streaming
    m = mk(c, "Gemischt", 80, eds=({"source": "amazon", "video": "HD"}, {"source": "uhd", "video": "4K"}))
    assert "Gemischt" not in titles(ask(c, c.a, k4="1", quelle="stream"))
    [x] = ask(c, c.a, k4="1")["filme"]
    assert x["m"]["id"] == m and x["ausgabe"]["source"] == "uhd"
    r = ask(c, c.a, k4="1", quelle="stream")
    assert not r["filme"] and {l["feld"] for l in r["lockern"]} == {"k4", "quelle"}


def test_seen_rejected_and_recent(duo):
    c, db = duo, duo.main.db
    a, b, d = mk(c, "Eins"), mk(c, "Zwei"), mk(c, "Drei")
    for m in (c.m, c.n):
        db.set_not_for_me(c.a, m, True)
    db.set_stars(c.a, a, 8)
    assert titles(ask(c, c.a, stand="neu")) == {"Zwei", "Drei"} and titles(ask(c, c.a, stand="wieder")) == {"Eins"}
    with db.as_profile(c.b):
        db.watched_today(b)
    assert "Zwei" in titles(ask(c, c.a)) and "Zwei" not in titles(ask(c, c.a, c.b)) | titles(ask(c, c.b))
    assert titles(ask(c, c.a, skip=[a])) == {"Zwei", "Drei"}


def test_taste_and_both(duo):
    c, db = duo, duo.main.db
    space = dict(genres=["Science Fiction"], words=["space", "astronaut", "future"], director="R. Aum")
    love = dict(genres=["Liebesfilm"], words=["wedding", "love", "paris"], director="L. Iebe")
    mild = dict(genres=["Komödie"], words=["friendship", "road trip"], director="M. Itte")
    for i in range(6):
        s, l, k = mk(c, f"Raum {i}", **space), mk(c, f"Liebe {i}", **love), mk(c, f"Mitte {i}", **mild)
        for pid, sv, lv in ((c.a, 10, 2), (c.b, 2, 10)):
            db.set_stars(pid, s, sv); db.set_stars(pid, l, lv); db.set_stars(pid, k, 7)
    mk(c, "Neu Raum", **space); mk(c, "Neu Liebe", **love); mk(c, "Neu Mitte", **mild)
    db.set_not_for_me(c.a, c.m, True); db.set_not_for_me(c.a, c.n, True)
    top = lambda *ids: ask(c, *ids, stand="neu")["filme"][0]
    assert top(c.a)["m"]["title"] == "Neu Raum" and top(c.b)["m"]["title"] in ("Neu Liebe",)
    both = top(c.a, c.b)
    assert both["m"]["title"] == "Neu Mitte" and len(both["personen"]) == 2       # Kompromiss statt 5 und 1
    [p] = top(c.a)["personen"]
    assert p["schaetzung"] >= 8 and all(w.startswith("Raum") for w in p["wie"]) and p["wie"]


def test_moods_collections_and_page(duo):
    c, db = duo, duo.main.db
    mk(c, "Coup", genres=["Krimi"], words=["heist"])
    for i in range(3):
        mk(c, f"Reihe {i}", collection_id=77, genres=["Horror"])
    assert titles(ask(c, c.a, stimmung="heist")) == {"Coup"}
    assert len(ask(c, c.a, stimmung="gruselig")["filme"]) == 1                    # nicht dreimal dieselbe Reihe
    with db.as_profile(c.a):
        t = db.tags()[0]
    db.toggle_tag(c.m, t["id"])
    assert titles(ask(c, c.a, stimmung=f"kat:{t['id']}")) == {"Film A"}
    page = c.get("/heute", headers=A).text
    assert "Was schaue ich heute?" in page and "noch keine Bewertungen" in page and page.count('class="tipp"') == 3
    assert page == c.get("/heute", headers=A).text                                # Neuladen ändert nichts
    part = c.get("/heute?stimmung=heist&zeit=90", headers={**A, "HX-Request": "true"}).text
    assert "<html" not in part and "Laufzeit weglassen" in part
    assert c.get("/heute?stimmung=kat:999&zeit=x&ohne=1,b&quelle=y", headers=A).status_code == 200
    switch(c, A, "beide")
    assert "Was schauen wir heute?" in c.get("/heute", headers=A).text


def test_empty_collection(client):  # noqa: F811
    assert client.get("/heute").status_code == 200


def test_keywords_are_fetched_once(client):  # noqa: F811
    from app.tmdb import TMDB
    calls = []

    def fake(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/movie/9/keywords"):
            return httpx.Response(200, json={"id": 9, "keywords": [{"id": 1, "name": "Heist "}]})
        if req.url.path.endswith("/tv/9/keywords"):
            return httpx.Response(200, json={"id": 9, "results": []})
        return httpx.Response(200, json={"id": 9})
    db, main = client.main.db, client.main
    a, b = db.add_movie({"title": "F", "tmdb_id": 9}), db.add_movie({"title": "S", "tmdb_id": 9, "media": "tv"})
    main.tmdb = TMDB("t", transport=httpx.MockTransport(fake))
    main._reihen_busy = False
    asyncio.run(main.sync_reihen())
    assert db.get_movie(a)["keywords"] == ["heist"] and db.movies_without_keywords() == []
    n = len(calls)
    asyncio.run(main.sync_reihen())
    assert not [x for x in calls[n:] if "keywords" in x]


def test_old_favorites_do_not_crowd_out_new_titles(duo):
    c, db = duo, duo.main.db
    for i in range(5):
        db.set_stars(c.a, mk(c, f"Alt {i}"), 10)
        mk(c, f"Neu {i}")
    db.set_not_for_me(c.a, c.m, True); db.set_not_for_me(c.a, c.n, True)
    assert sum(t.startswith("Alt") for t in titles(ask(c, c.a))) == 1
    assert all(t.startswith("Alt") for t in titles(ask(c, c.a, stand="wieder")))
