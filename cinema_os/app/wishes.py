"""Sammlungscheck, Wunschliste und Dubletten. Wünsche zählen nie zum Besitz."""
from __future__ import annotations

from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS wishes (
    id INTEGER PRIMARY KEY,
    tmdb_id INTEGER NOT NULL,
    media TEXT NOT NULL DEFAULT 'movie',
    title TEXT NOT NULL,
    year INTEGER,
    poster_path TEXT,
    format TEXT NOT NULL DEFAULT 'egal',
    profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    done_at TEXT,
    done_edition TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_wishes_open ON wishes(tmdb_id, media) WHERE done_at IS NULL;
-- „Interessiert mich nicht“: art = teil (TMDB-Film), reihe (TMDB-Reihe) oder doppelt (Film-ID, Mehrfachkauf ist Absicht)
CREATE TABLE IF NOT EXISTS dismissed (
    art TEXT NOT NULL,
    ref INTEGER NOT NULL,
    title TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (art, ref)
);
"""
FORMATS = {"egal": "Egal", "4k": "4K (Stream oder Disc)", "disc": "Auf Disc", "uhd": "4K UHD-Disc"}
DISCS = ("uhd", "bluray", "dvd")
ARTEN = ("teil", "reihe", "doppelt")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fulfils(e: dict, fmt: str) -> bool:
    """Erfüllt diese Ausgabe den Wunsch? Nur Käufe zählen, ein HD-Kauf erfüllt keinen 4K-Wunsch."""
    if e["kind"] != "kauf":
        return False
    return {"egal": True, "4k": e.get("video") == "4K", "disc": e["source"] in DISCS, "uhd": e["source"] == "uhd"}[fmt]


def same_copy(a: dict, b: dict) -> bool:
    """Gleiche Fassung? Unterschiede zählen nur, wenn beide Seiten die Angabe kennen (fehlender Schlüssel = unbekannt)."""
    if a["source"] != b["source"] or str(a.get("season") or "") != str(b.get("season") or ""):
        return False
    if a.get("ean") and b.get("ean") and a["ean"] != b["ean"]:
        return False
    for key in ("video", "cut", "steelbook"):
        if key in a and key in b:
            x, y = a[key] or None, b[key] or None
            if x != y and (key != "video" or (x and y)):
                return False
    return True


def released(part: dict) -> bool | None:
    """True/False, None = kein gesicherter Termin."""
    if part.get("date"):
        return part["date"] <= datetime.now(timezone.utc).date().isoformat()
    return True if part.get("released") else None if not part.get("year") else False


class WishStore:
    """Teil von Database."""

    # ---------- Wünsche ----------
    def wishes(self, done: bool = False) -> list[dict]:
        with self.conn() as c:
            rows = [dict(r) for r in c.execute(
                f"""SELECT w.*, p.name AS person, p.color, m.id AS movie_id FROM wishes w
                    LEFT JOIN profiles p ON p.id=w.profile_id LEFT JOIN movies m ON m.tmdb_id=w.tmdb_id AND m.media=w.media
                    WHERE w.done_at IS {'NOT NULL ORDER BY w.done_at DESC LIMIT 50' if done else 'NULL ORDER BY w.created_at DESC, w.id DESC'}""")]
            for w in rows:
                w["editions"] = [dict(e) for e in c.execute(
                    "SELECT * FROM editions WHERE movie_id=? AND kind='kauf' ORDER BY id", (w["movie_id"],))]
        return rows

    def wish_ids(self) -> dict[tuple[int, str], int]:
        with self.conn() as c:
            return {(r[0], r[1]): r[2] for r in c.execute("SELECT tmdb_id, media, id FROM wishes WHERE done_at IS NULL")}

    def _owned(self, c, tmdb_id: int, media: str) -> list[dict]:
        return [dict(e) for e in c.execute("SELECT e.* FROM editions e JOIN movies m ON m.id=e.movie_id "
                                           "WHERE m.tmdb_id=? AND m.media=?", (tmdb_id, media))]

    def add_wish(self, data: dict, fmt: str = "egal") -> str:
        """'neu', 'geaendert' (stand schon drauf) oder 'vorhanden' (die Sammlung erfüllt den Wunsch bereits)."""
        fmt = fmt if fmt in FORMATS else "egal"
        media = "tv" if data.get("media") == "tv" else "movie"
        with self.conn() as c:
            if any(fulfils(e, fmt) for e in self._owned(c, data["tmdb_id"], media)):
                return "vorhanden"
            if c.execute("UPDATE wishes SET format=? WHERE tmdb_id=? AND media=? AND done_at IS NULL",
                         (fmt, data["tmdb_id"], media)).rowcount:
                return "geaendert"
            c.execute("INSERT INTO wishes (tmdb_id, media, title, year, poster_path, format, profile_id, created_at) "
                      "VALUES (?,?,?,?,?,?,?,?)", (data["tmdb_id"], media, data["title"], data.get("year"),
                                                   data.get("poster_path"), fmt, self.view()[0], now()))
            return "neu"

    def set_wish_format(self, wish_id: int, fmt: str) -> bool:
        with self.conn() as c:
            w = c.execute("SELECT * FROM wishes WHERE id=? AND done_at IS NULL", (wish_id,)).fetchone()
            if not w or fmt not in FORMATS or any(fulfils(e, fmt) for e in self._owned(c, w["tmdb_id"], w["media"])):
                return False
            c.execute("UPDATE wishes SET format=? WHERE id=?", (fmt, wish_id))
            return True

    def delete_wish(self, wish_id: int) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM wishes WHERE id=?", (wish_id,))

    def settle_wishes(self) -> list[str]:
        """Nach jeder Änderung der Sammlung: passende Käufe haken Wünsche ab."""
        done = []
        with self.conn() as c:
            for w in c.execute("SELECT * FROM wishes WHERE done_at IS NULL").fetchall():
                hit = next((e for e in self._owned(c, w["tmdb_id"], w["media"]) if fulfils(e, w["format"])), None)
                if hit:
                    c.execute("UPDATE wishes SET done_at=?, done_edition=? WHERE id=?",
                              (now(), hit["source"] + (f"|{hit['video']}" if hit["video"] else ""), w["id"]))
                    done.append(w["title"])
        return done

    # ---------- Ausblenden ----------
    def dismissed(self) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM dismissed ORDER BY title COLLATE NOCASE")]

    def dismiss(self, art: str, ref: int, title: str = "", undo: bool = False) -> None:
        if art not in ARTEN:
            return
        with self.conn() as c:
            if undo:
                c.execute("DELETE FROM dismissed WHERE art=? AND ref=?", (art, ref))
            else:
                c.execute("INSERT OR REPLACE INTO dismissed VALUES (?,?,?,?)", (art, ref, title[:200], now()))

    # ---------- Sammlungscheck ----------
    def check(self) -> dict:
        """Lücken in TMDB-Reihen. Nur gesichert erschienene Teile zählen, Leihen gelten nicht als Besitz.
        Eigene Universen haben keine Soll-Liste und bekommen deshalb keine Quote."""
        hidden = {(d["art"], d["ref"]) for d in self.dismissed()}
        wishes = self.wish_ids()
        with self.conn() as c:
            owned = {r[0] for r in c.execute("SELECT m.tmdb_id FROM movies m JOIN editions e ON e.movie_id=m.id "
                                             "WHERE m.media='movie' AND e.kind!='leihe'")}
            rented = {r[0] for r in c.execute("SELECT m.tmdb_id FROM movies m JOIN editions e ON e.movie_id=m.id "
                                              "WHERE m.media='movie' AND e.kind='leihe'")} - owned
        out = {"eins": [], "mehr": [], "angekuendigt": [], "unklar": [], "voll": 0}
        for r in self.reihen():
            if r["kind"] != "tmdb" or not r["parts"] or ("reihe", r["tmdb_id"]) in hidden:
                continue
            groups = {True: [], False: [], None: []}
            have = 0
            for p in r["parts"]:
                if p["tmdb_id"] in owned:
                    have += 1
                elif ("teil", p["tmdb_id"]) not in hidden:
                    groups[released(p)].append({**p, "geliehen": p["tmdb_id"] in rented,
                                                "wunsch": wishes.get((p["tmdb_id"], "movie"))})
            item = {"r": r, "have": have, "soll": have + len(groups[True])}
            if groups[True]:
                out["eins" if len(groups[True]) == 1 else "mehr"].append({**item, "teile": groups[True]})
            elif have:
                out["voll"] += 1
            if groups[False]:
                out["angekuendigt"].append({**item, "teile": groups[False]})
            if groups[None]:
                out["unklar"].append({**item, "teile": groups[None]})
        # am weitesten komplette Reihen zuerst
        out["eins"].sort(key=lambda x: (-x["have"], x["r"]["name"].lower()))
        out["mehr"].sort(key=lambda x: (-x["have"] / x["soll"], len(x["teile"]), x["r"]["name"].lower()))
        out["angekuendigt"].sort(key=lambda x: (x["teile"][0].get("date") or str(x["teile"][0].get("year") or 9999)))
        return out

    def duplicates(self) -> list[dict]:
        """Filme mit zwei Käufen derselben Fassung (gleiche Quelle, Staffel, Schnitt, Bild, Steelbook und Notiz)."""
        hidden = {d["ref"] for d in self.dismissed() if d["art"] == "doppelt"}
        by_movie: dict[int, list[dict]] = {}
        with self.conn() as c:
            for e in c.execute("SELECT e.*, m.title, m.year, m.poster_path FROM editions e JOIN movies m ON m.id=e.movie_id "
                               "WHERE e.kind='kauf' ORDER BY m.title COLLATE NOCASE, e.id"):
                by_movie.setdefault(e["movie_id"], []).append(dict(e))
        out = []
        for mid, eds in by_movie.items():
            twins = [e for e in eds if any(o is not e and same_copy(e, o) and (e["note"] or "") == (o["note"] or "")
                                           for o in eds)]
            if twins and mid not in hidden:
                out.append({"id": mid, "title": eds[0]["title"], "year": eds[0]["year"], "poster_path": eds[0]["poster_path"],
                            "editions": twins})
        return out

    def twin(self, movie_id: int | None, edition: dict) -> dict | None:
        """Gibt es von diesem Film schon einen Kauf in derselben Fassung?"""
        if not movie_id or edition.get("kind", "kauf") != "kauf":
            return None
        with self.conn() as c:
            return next((dict(e) for e in c.execute("SELECT * FROM editions WHERE movie_id=? AND kind='kauf'", (movie_id,))
                         if same_copy(edition, dict(e))), None)

    def upgrades(self, limit: int = 24) -> list[dict]:
        """Hoch bewertete Filme, die es bisher nur in DVD-Qualität gibt."""
        wishes = self.wish_ids()
        with self.conn() as c:
            rows = [dict(r) for r in c.execute(
                """SELECT m.id, m.tmdb_id, m.media, m.title, m.year, m.poster_path, MAX(p.stars) AS stars FROM movies m
                   JOIN profile_movies p ON p.movie_id=m.id AND p.stars>=8
                   WHERE m.tmdb_id IS NOT NULL AND m.media='movie'
                     AND EXISTS (SELECT 1 FROM editions e WHERE e.movie_id=m.id AND e.kind='kauf')
                     AND NOT EXISTS (SELECT 1 FROM editions e WHERE e.movie_id=m.id AND e.kind='kauf'
                                     AND NOT (e.source IN ('dvd','vhs') OR COALESCE(e.video,'')='SD'))
                   GROUP BY m.id ORDER BY stars DESC, m.title COLLATE NOCASE LIMIT ?""", (limit,))]
        return [{**r, "wunsch": wishes.get((r["tmdb_id"], r["media"]))} for r in rows]

    # ---------- Sicherung ----------
    def export_wishes(self, c) -> dict:
        return {"wishes": [dict(r) for r in c.execute("SELECT * FROM wishes ORDER BY id")],
                "dismissed": [dict(r) for r in c.execute("SELECT * FROM dismissed ORDER BY art, ref")]}

    def import_wishes(self, payload: dict, people: dict, id_map: dict) -> None:
        with self.conn() as c:
            for w in payload.get("wishes", []):
                if c.execute("SELECT 1 FROM wishes WHERE tmdb_id=? AND media=? AND (created_at=? OR (done_at IS NULL AND ? IS NULL))",
                             (w["tmdb_id"], w["media"], w["created_at"], w.get("done_at"))).fetchone():
                    continue
                c.execute("INSERT INTO wishes (tmdb_id, media, title, year, poster_path, format, profile_id, created_at, "
                          "done_at, done_edition) VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (w["tmdb_id"], w["media"], w["title"], w.get("year"), w.get("poster_path"),
                           w["format"] if w.get("format") in FORMATS else "egal", people.get(w.get("profile_id")),
                           w["created_at"], w.get("done_at"), w.get("done_edition")))
            for d in payload.get("dismissed", []):
                ref = id_map.get(d["ref"]) if d["art"] == "doppelt" else d["ref"]     # Film-IDs sind neu vergeben
                if d["art"] in ARTEN and ref:
                    c.execute("INSERT OR IGNORE INTO dismissed VALUES (?,?,?,?)", (d["art"], ref, d.get("title"), d["created_at"]))
