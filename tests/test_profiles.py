"""Profile: Kontozuordnung, getrennte Sterne/Kategorien, Umschalter, Schnellbewertung, Migration."""
import json
import sqlite3

import pytest

from test_app import client  # noqa: F401  (Fixture)

A = {"X-Remote-User-Id": "u-anna", "X-Remote-User-Name": "anna", "X-Remote-User-Display-Name": "Anna"}
B = {"X-Remote-User-Id": "u-ben", "X-Remote-User-Name": "ben", "X-Remote-User-Display-Name": "Ben"}
G = {"X-Remote-User-Id": "u-gast", "X-Remote-User-Name": "gast", "X-Remote-User-Display-Name": "Gast"}


@pytest.fixture()
def duo(client):  # noqa: F811
    db = client.main.db
    a = db.profiles()[0]["id"]
    client.post(f"/profile/{a}", data={"name": "Anna", "color": "#e8b04a"})
    client.post("/profile", data={"name": "Ben", "color": "#39b8e6"})
    client.a, client.b = [p["id"] for p in db.profiles()]
    client.m = db.add_movie({"title": "Film A", "rating": 7})
    client.n = db.add_movie({"title": "Film B", "rating": 6})
    for m in (client.m, client.n):
        db.add_edition(m, {"source": "apple"})
    return client


def person(c, movie, pid):
    return next(p for p in c.main.db.get_movie(movie)["personen"] if p["id"] == pid)


def switch(c, headers, sicht, back="/"):
    r = c.post("/profil/wechseln", data={"sicht": str(sicht), "zurueck": back}, headers=headers, follow_redirects=False)
    return r


def test_accounts_link_by_name_and_strangers_are_locked_out(duo):
    c = duo
    assert c.get("/", headers=G).status_code == 200              # noch kein Konto verbunden: offen
    assert c.get("/", headers=A).status_code == 200
    r = c.get("/sammlung", headers=G)
    assert r.status_code == 403 and "Film A" not in r.text and "Gast" in r.text
    assert c.get("/export.json", headers=G).status_code == 403
    assert c.post(f"/film/{c.m}/loeschen", headers=G).status_code == 403 and c.main.db.get_movie(c.m)
    c.post("/konten", data={"user_id": "u-gast", "zuordnung": "geteilt"}, headers=A)
    assert c.get("/sammlung", headers=G).status_code == 200
    c.post("/konten", data={"user_id": "u-gast", "zuordnung": "gesperrt"}, headers=A)
    assert c.get("/sammlung", headers=G).status_code == 403
    c.post("/konten", data={"user_id": "u-anna", "zuordnung": "gesperrt"}, headers=A)   # sich selbst nicht
    assert c.get("/", headers=A).status_code == 200


def test_linking_someone_else_does_not_lock_out_yourself(duo):
    c = duo
    c.get("/", headers=G)
    c.main.db.account("u-x", ["Xaver"])
    c.post("/konten", data={"user_id": "u-x", "zuordnung": str(c.b)}, headers=G)
    assert c.main.db.accounts_linked() and c.get("/einstellungen", headers=G).status_code == 200


def test_stars_watched_and_tags_are_personal(duo):
    c, db = duo, duo.main.db
    c.post(f"/film/{c.m}/sterne", data={"profil": c.a, "sterne": "9"}, headers=A)
    assert person(c, c.m, c.a)["stars"] == 9 and person(c, c.m, c.a)["watched"]
    assert person(c, c.m, c.a)["watched_at"] is None and not person(c, c.m, c.b)["watched"]
    # Ben darf nicht für Anna schreiben, sieht aber ihre Sterne
    assert c.post(f"/film/{c.m}/sterne", data={"profil": c.a, "sterne": "1"}, headers=B).status_code == 409
    page = c.get(f"/film/{c.m}", headers=B).text
    assert "Anna: ★ 4,5" in page and "noch nicht bewertet" in page
    assert "4,5" in c.get("/sammlung", headers=A).text and "4,5" not in c.get("/sammlung", headers=B).text
    # gleicher Stern nimmt die Wertung zurück, gesehen bleibt
    c.post(f"/film/{c.m}/sterne", data={"profil": c.a, "sterne": "9"}, headers=A)
    assert person(c, c.m, c.a)["stars"] is None and person(c, c.m, c.a)["watched"]
    # Kategorien
    c.post("/kategorien", data={"name": "Alltime Favorite", "on_home": "1"}, headers=B)
    with db.as_profile(c.b):
        [t] = db.tags()
    assert t["name"] == "Alltime Favorite" and t["on_home"]
    with db.as_profile(c.a):
        assert len(db.tags()) == 2 and t["id"] not in [x["id"] for x in db.tags()]
    c.post(f"/kategorien/{t['id']}/loeschen", headers=A)          # fremde Kategorie: keine Wirkung
    c.post(f"/film/{c.m}/kategorie/{t['id']}", headers=A)
    with db.as_profile(c.b):
        assert db.tags()[0]["count"] == 0


def test_switch_both_and_filters(duo):
    c, db = duo, duo.main.db
    r = switch(c, A, "beide", "/sammlung")
    assert r.headers["location"] == "/sammlung" and "Max-Age=43200" in r.headers["set-cookie"]
    assert switch(c, A, "beide", "//boese.example").headers["location"] == "/"
    page = c.get(f"/film/{c.m}", headers=A).text
    assert page.count('class="brow"') == 2
    c.post(f"/film/{c.m}/gesehen", data={"wann": "heute"}, headers=A)
    assert person(c, c.m, c.a)["watched_at"] and person(c, c.m, c.b)["watched_at"]
    c.post(f"/film/{c.n}/sterne", data={"profil": c.b, "sterne": "8"}, headers=A)
    # der Umschalter gilt nicht für ein anderes Konto im selben Browser
    c.get("/", headers=B)
    assert c.get(f"/film/{c.m}", headers=B).text.count('class="brow"') == 1
    titles = lambda st, *ids: [m["title"] for m in _list(db, ids, st)]
    assert titles("ungesehen", c.a) == ["Film B"] and titles("ungesehen", c.b) == []
    assert titles("gesehen", c.a, c.b) == ["Film A"] and titles("ungesehen", c.a, c.b) == []
    assert titles("sterne4", c.b) == ["Film B"] and titles("sterne4", c.a, c.b) == []
    with db.as_profile(c.b):
        assert [m["title"] for m in db.list_movies(sort="stars")] == ["Film B", "Film A"]
        assert [m["title"] for m in db.list_movies(sort="lange")] == ["Film B", "Film A"]   # ohne Datum zuerst
        assert db.stats()["unwatched"] == 0
    # Sensoren zählen immer für das erste Profil
    with db.as_profile(c.b):
        assert c.main.full_stats()["unwatched"] == 1
    for path in ("/", "/sammlung?status=gesehen&sort=stars", "/bewerten", "/einstellungen", "/reihen"):
        assert c.get(path, headers=A).status_code == 200


def _list(db, ids, status):
    with db.as_profile(*ids):
        return db.list_movies(status=status, sort="title")


def test_quick_rating(duo):
    c, db = duo, duo.main.db
    c.main.db.toggle_watched(c.n)                                 # Gesehenes kommt zuerst
    assert "Film B" in c.get("/bewerten", headers=A).text
    r = c.post(f"/bewerten/{c.n}", data={"profil": c.a, "wert": "7"}, headers=A)
    assert "Film A" in r.text and "Zuletzt: <b>Film B</b>" in r.text and "★ 3,5" in r.text and "Ändern" in r.text and "1 bewertet · 1 offen" in r.text
    r = c.post(f"/bewerten/{c.m}", data={"profil": c.a, "wert": "ungesehen"}, headers=A)
    assert "Alles durch" in r.text and not person(c, c.m, c.a)["watched"]
    r = c.post(f"/bewerten/{c.m}", data={"profil": c.a, "wert": "zurueck"}, headers=A)
    assert "Film A" in r.text and "1 offen" in r.text
    c.post(f"/bewerten/{c.m}", data={"profil": c.a, "wert": "ungesehen"}, headers=A)
    with db.as_profile(c.a):
        db.watched_today(c.m)                                     # später gesehen: wieder dran
    assert db.next_to_rate(c.a)[0] == c.m
    assert c.post(f"/bewerten/{c.m}", data={"profil": c.b, "wert": "7"}, headers=A).status_code == 409
    assert db.next_to_rate(c.b)[1] == {"offen": 2, "bewertet": 0}


def test_profile_backup_and_delete(duo, tmp_path):
    from app.db import Database
    c, db = duo, duo.main.db
    db.set_stars(c.a, c.m, 9); db.set_stars(c.b, c.m, 2); db.set_not_for_me(c.b, c.n, True)
    with db.as_profile(c.b):
        db.toggle_tag(c.n, db.add_tag("Romantik"))
    data = json.loads(json.dumps(db.export()))
    new = Database(tmp_path / "x" / "neu.db")
    for _ in range(2):
        new.import_data(data)
        out = new.export()
        assert [p["name"] for p in out["profiles"]] == ["Anna", "Ben"]
        cut = lambda rows: [{k: v for k, v in r.items() if k != "updated_at"} for r in rows]
        assert cut(out["profile_movies"]) == cut(data["profile_movies"])
        assert sorted(t["name"] for t in out["tags"]) == sorted(t["name"] for t in data["tags"])
        assert len(out["movie_tags"]) == 1
    old = {k: v for k, v in data.items() if k not in ("profiles", "profile_movies")}     # Sicherung von vor 0.7
    for t in old["tags"]:
        t.pop("profile_id")
    legacy = Database(tmp_path / "y" / "alt.db")
    legacy.import_data(old)
    assert [r["watched"] for r in legacy.export()["profile_movies"]] == [1]
    # Löschen nimmt nur Persönliches mit, das letzte Profil bleibt
    c.get("/", headers=B)
    c.post(f"/profile/{c.b}/loeschen", headers=A)
    assert len(db.profiles()) == 1 and len(db.get_movie(c.m)["editions"]) == 1
    assert c.get("/", headers=B).status_code in (200, 403)
    c.post(f"/profile/{c.a}/loeschen", headers=A)
    assert len(db.profiles()) == 1


def test_merge_keeps_stars_of_both(duo):
    c, db = duo, duo.main.db
    db.relink_movie(c.m, {"tmdb_id": 5, "title": "Ziel"})
    db.set_stars(c.a, c.m, 9); db.set_stars(c.b, c.n, 4); db.set_stars(c.a, c.n, 3)
    db.relink_movie(c.n, {"tmdb_id": 5, "title": "Ziel"})
    assert person(c, c.m, c.a)["stars"] == 9 and person(c, c.m, c.b)["stars"] == 4


def test_migration_from_schema_5(tmp_path, client):  # noqa: F811
    from app.db import SCHEMA, Database
    p = tmp_path / "v5.db"
    con = sqlite3.connect(p)
    con.executescript("""CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        color TEXT NOT NULL DEFAULT '#e8b04a', on_home INTEGER NOT NULL DEFAULT 0, position INTEGER NOT NULL DEFAULT 0);"""
                      + SCHEMA)
    con.executescript("""
        INSERT INTO movies (id, title, watched, added_at, updated_at) VALUES (1,'A',1,'x','2026-01-01'),(2,'B',0,'x','x');
        INSERT INTO tags VALUES (3,'Lieblinge','#123456',1,0),(8,'Heist','#654321',0,4);
        INSERT INTO movie_tags VALUES (1,3,'t'),(2,8,'t');
        INSERT INTO meta VALUES ('tags_seeded','1');""")
    con.commit(); con.close()
    for _ in range(2):                                            # zweiter Start ändert nichts mehr
        db = Database(p)
        assert [(t["id"], t["name"], t["color"], t["on_home"], t["count"]) for t in db.tags()] == \
            [(3, "Lieblinge", "#123456", 1, 1), (8, "Heist", "#654321", 0, 1)]
        assert db.get_movie(1)["watched"] == 1 and db.get_movie(2)["watched"] == 0
        with db.conn() as c:
            assert not c.execute("PRAGMA foreign_key_check").fetchall()
            assert "REFERENCES tags(" in c.execute("SELECT sql FROM sqlite_master WHERE name='movie_tags'").fetchone()[0]
    db.delete_tag(3)
    assert db.get_movie(1)["tag_ids"] == []
