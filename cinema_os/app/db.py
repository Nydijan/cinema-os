"""SQLite-Datenbank: ein Film hat beliebig viele Ausgaben (Kauf, Leihe, Disc)."""
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import profiles, wishes

SCHEMA_VERSION = 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS movies (
    id INTEGER PRIMARY KEY,
    tmdb_id INTEGER,
    media TEXT NOT NULL DEFAULT 'movie',
    imdb_id TEXT,
    omdb TEXT,
    seasons INTEGER,
    title TEXT NOT NULL,
    original_title TEXT,
    year INTEGER,
    runtime INTEGER,
    overview TEXT,
    genres TEXT DEFAULT '[]',
    director TEXT,
    cast TEXT DEFAULT '[]',
    poster_path TEXT,
    backdrop_path TEXT,
    collection_name TEXT,
    collection_id INTEGER,
    keywords TEXT,
    rating REAL,
    trailer_key TEXT,
    watched INTEGER DEFAULT 0,
    added_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (tmdb_id, media)
);
CREATE TABLE IF NOT EXISTS editions (
    id INTEGER PRIMARY KEY,
    movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'kauf',
    purchase_date TEXT,
    price REAL,
    order_id TEXT,
    store_id TEXT,
    video TEXT,
    hdr TEXT,
    audio TEXT,
    cut TEXT,
    steelbook INTEGER DEFAULT 0,
    deep_link TEXT,
    note TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_editions_movie ON editions(movie_id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    order_id TEXT,
    store_id TEXT,
    raw_title TEXT NOT NULL,
    title TEXT NOT NULL,
    media TEXT NOT NULL DEFAULT 'movie',
    kind TEXT NOT NULL DEFAULT 'offen',
    price REAL,
    purchase_date TEXT,
    artwork TEXT,
    disc TEXT,
    source TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    tmdb_id INTEGER,
    match_title TEXT,
    match_year INTEGER,
    match_poster TEXT,
    confidence REAL DEFAULT 0,
    movie_id INTEGER REFERENCES movies(id) ON DELETE SET NULL,
    message_id TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (provider, order_id, raw_title)
);
CREATE INDEX IF NOT EXISTS idx_imports_status ON imports(status);
CREATE TABLE IF NOT EXISTS seen_messages (
    message_id TEXT PRIMARY KEY,
    mailbox TEXT,
    seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS movie_tags (
    movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    added_at TEXT NOT NULL,
    PRIMARY KEY (movie_id, tag_id)
);
-- Reihen: automatisch aus TMDB-Collections (kind='tmdb') oder selbst angelegte Universen (kind='eigen').
CREATE TABLE IF NOT EXISTS reihen (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'eigen',
    tmdb_id INTEGER UNIQUE,
    name TEXT NOT NULL,
    overview TEXT,
    poster_path TEXT,
    backdrop_path TEXT,
    cover TEXT,
    parts TEXT,
    fetched_at TEXT,
    sort TEXT NOT NULL DEFAULT 'year',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reihe_movies (
    reihe_id INTEGER NOT NULL REFERENCES reihen(id) ON DELETE CASCADE,
    movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (reihe_id, movie_id)
);
"""

DEFAULT_TAGS = [("Alltime Favorite", "#e8b04a", 1), ("Guilty Pleasure", "#e0609a", 0)]
TAG_COLORS = ["#e8b04a", "#e0609a", "#39b8e6", "#8a7cf0", "#5cc98a", "#e8734a", "#c9ccd4"]
COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")


def safe_color(color: str | None) -> str | None:
    """Nur #rrggbb – die Farbe landet ungequotet in style="--tag: …"."""
    return color if isinstance(color, str) and COLOR_RE.fullmatch(color) else None

SOURCES = {
    "apple": "Apple TV",
    "amazon": "Prime Video",
    "uhd": "UHD Blu-ray",
    "bluray": "Blu-ray",
    "dvd": "DVD",
    "vhs": "VHS",
    "other": "Sonstige",
}
KINDS = {"kauf": "Kauf", "leihe": "Leihe", "offen": "Kauf oder Leihe offen"}
DIGITAL = {"apple", "amazon"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


MOVIE_COLS = ("id, tmdb_id, title, original_title, year, runtime, overview, genres, director, \"cast\", poster_path, "
              "backdrop_path, collection_name, rating, trailer_key, watched, added_at, updated_at")


def migrate_movies_v5(path: Path) -> None:
    """Bis Schema 4 war tmdb_id allein eindeutig. Serien haben eigene TMDB-IDs, die mit Film-IDs
    kollidieren können – daher Neuaufbau mit UNIQUE(tmdb_id, media) und Spalten für Serien/OMDb."""
    c = sqlite3.connect(path)
    try:
        cols = {r[1] for r in c.execute("PRAGMA table_info(movies)")}
        if not cols or "media" in cols:
            return
        c.execute("PRAGMA foreign_keys = OFF")
        c.executescript(f"""
            BEGIN;
            CREATE TABLE movies_v5 (
                id INTEGER PRIMARY KEY, tmdb_id INTEGER, media TEXT NOT NULL DEFAULT 'movie', imdb_id TEXT,
                omdb TEXT, seasons INTEGER, title TEXT NOT NULL, original_title TEXT, year INTEGER, runtime INTEGER,
                overview TEXT, genres TEXT DEFAULT '[]', director TEXT, cast TEXT DEFAULT '[]', poster_path TEXT,
                backdrop_path TEXT, collection_name TEXT, rating REAL, trailer_key TEXT, watched INTEGER DEFAULT 0,
                added_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE (tmdb_id, media));
            INSERT INTO movies_v5 ({MOVIE_COLS}) SELECT {MOVIE_COLS} FROM movies;
            DROP TABLE movies;
            ALTER TABLE movies_v5 RENAME TO movies;
            COMMIT;
        """)
        bad = c.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise RuntimeError(f"Fremdschlüssel nach Migration fehlerhaft: {bad[:3]}")
    finally:
        c.execute("PRAGMA foreign_keys = ON")
        c.close()


class Database(profiles.ProfileStore, wishes.WishStore):
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            migrate_movies_v5(self.path)
            profiles.migrate_v6(self.path)
        with self.conn() as c:
            c.executescript(profiles.SCHEMA + SCHEMA + wishes.SCHEMA)
            self._ensure_profile(c)
            if not c.execute("SELECT value FROM meta WHERE key='tags_seeded'").fetchone():
                for i, (name, color, home) in enumerate(DEFAULT_TAGS):
                    c.execute("INSERT OR IGNORE INTO tags (profile_id, name, color, on_home, position) "
                              "SELECT MIN(id),?,?,?,? FROM profiles", (name, color, home, i))
                c.execute("INSERT INTO meta VALUES ('tags_seeded', '1')")
            if not c.execute("SELECT value FROM meta WHERE key='mails_neu_lesen_103'").fetchone():
                # Belege ohne erkannte Position noch einmal lesen (neues Prime-Format)
                c.execute("DELETE FROM seen_messages WHERE message_id NOT IN "
                          "(SELECT message_id FROM imports WHERE message_id IS NOT NULL)")
                c.execute("INSERT INTO meta VALUES ('mails_neu_lesen_103', '1')")
            cols = {r["name"] for r in c.execute("PRAGMA table_info(editions)")}
            if "ean" not in cols:
                c.execute("ALTER TABLE editions ADD COLUMN ean TEXT")
            if "season" not in cols:
                c.execute("ALTER TABLE editions ADD COLUMN season TEXT")
            if "est_price" not in cols:                    # Schätzwert, getrennt vom echten Kaufpreis
                c.execute("ALTER TABLE editions ADD COLUMN est_price REAL")
                c.execute("ALTER TABLE editions ADD COLUMN est_source TEXT")
            if "watch_count" not in {r["name"] for r in c.execute("PRAGMA table_info(profile_movies)")}:
                c.execute("ALTER TABLE profile_movies ADD COLUMN watch_count INTEGER NOT NULL DEFAULT 0")
            if "collection_id" not in {r["name"] for r in c.execute("PRAGMA table_info(movies)")}:
                c.execute("ALTER TABLE movies ADD COLUMN collection_id INTEGER")
            if "keywords" not in {r["name"] for r in c.execute("PRAGMA table_info(movies)")}:
                c.execute("ALTER TABLE movies ADD COLUMN keywords TEXT")           # leer = noch nicht abgefragt
            c.execute("CREATE INDEX IF NOT EXISTS idx_movies_collection ON movies(collection_id)")
            icols = {r["name"] for r in c.execute("PRAGMA table_info(imports)")}
            if "match_media" not in icols:
                c.execute("ALTER TABLE imports ADD COLUMN match_media TEXT")
            c.execute("CREATE INDEX IF NOT EXISTS idx_editions_ean ON editions(ean)")
            c.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # ---------- Filme ----------
    def add_movie(self, data: dict) -> int:
        """Legt einen Film an oder gibt die ID eines vorhandenen (gleiche TMDB-ID) zurück."""
        media = "tv" if data.get("media") == "tv" else "movie"
        with self.conn() as c:
            if data.get("tmdb_id"):
                row = c.execute("SELECT id FROM movies WHERE tmdb_id=? AND media=?", (data["tmdb_id"], media)).fetchone()
                if row:
                    return row["id"]
            ts = now()
            cur = c.execute(
                """INSERT INTO movies (tmdb_id, media, imdb_id, seasons, title, original_title, year, runtime, overview,
                   genres, director, cast, poster_path, backdrop_path, collection_name, rating, trailer_key,
                   added_at, updated_at, collection_id, keywords) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    data.get("tmdb_id"), media, data.get("imdb_id"), data.get("seasons"),
                    data["title"], data.get("original_title"), data.get("year"),
                    data.get("runtime"), data.get("overview"), json.dumps(data.get("genres") or []),
                    data.get("director"), json.dumps(data.get("cast") or []), data.get("poster_path"),
                    data.get("backdrop_path"), data.get("collection_name"), data.get("rating"),
                    data.get("trailer_key"), ts, ts, data.get("collection_id"), _words(data),
                ),
            )
            return cur.lastrowid

    def get_movie(self, movie_id: int) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM movies WHERE id=?", (movie_id,)).fetchone()
            if not row:
                return None
            movie = _movie(row)
            movie["editions"] = [dict(e) for e in c.execute(
                "SELECT * FROM editions WHERE movie_id=? ORDER BY created_at", (movie_id,))]
            movie["tag_ids"] = [r[0] for r in c.execute("SELECT tag_id FROM movie_tags WHERE movie_id=?", (movie_id,))]
        return self.personal([movie])[0]

    def relink_movie(self, movie_id: int, data: dict) -> int:
        """Ordnet einem Film andere TMDB-Daten zu. Gibt es den Ziel-Film schon,
        wandern Versionen, Kategorien und „gesehen“ dorthin und der alte Eintrag entfällt."""
        with self.conn() as c:
            media = "tv" if data.get("media") == "tv" else "movie"
            other = c.execute("SELECT id FROM movies WHERE tmdb_id=? AND media=? AND id<>?",
                              (data.get("tmdb_id"), media, movie_id)).fetchone()
            if other:
                target = other["id"]
                c.execute("UPDATE editions SET movie_id=? WHERE movie_id=?", (target, movie_id))
                c.execute("INSERT OR IGNORE INTO movie_tags (movie_id, tag_id) SELECT ?, tag_id FROM movie_tags WHERE movie_id=?",
                          (target, movie_id))
                self.merge_personal(c, movie_id, target)
                c.execute("UPDATE imports SET movie_id=? WHERE movie_id=?", (target, movie_id))
                c.execute("DELETE FROM movies WHERE id=?", (movie_id,))
                return target
            c.execute(
                """UPDATE movies SET tmdb_id=?, media=?, imdb_id=?, seasons=?, omdb=NULL, title=?, original_title=?,
                   year=?, runtime=?, overview=?, genres=?, director=?, cast=?, poster_path=?, backdrop_path=?,
                   collection_name=?, rating=?, trailer_key=?, updated_at=?, collection_id=?, keywords=? WHERE id=?""",
                (data.get("tmdb_id"), media, data.get("imdb_id"), data.get("seasons"), data["title"], data.get("original_title"), data.get("year"), data.get("runtime"),
                 data.get("overview"), json.dumps(data.get("genres") or []), data.get("director"),
                 json.dumps(data.get("cast") or []), data.get("poster_path"), data.get("backdrop_path"),
                 data.get("collection_name"), data.get("rating"), data.get("trailer_key"), now(),
                 data.get("collection_id"), _words(data), movie_id))
            return movie_id

    def delete_movie(self, movie_id: int) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM movies WHERE id=?", (movie_id,))

    def list_movies(self, q: str = "", genre: str = "", source: str = "", sort: str = "added",
                    only_owned: bool = False, tag: int | None = None, limit: int | None = None,
                    media: str = "", reihe: int | None = None, status: str = "", bild: str = "") -> list[dict]:
        ids = ",".join(str(i) for i in self.view())
        pm = f"FROM profile_movies pm WHERE pm.movie_id=m.id AND pm.profile_id IN ({ids})"
        sql = """SELECT m.*, GROUP_CONCAT(DISTINCT e.source) AS sources,
                        MAX(CASE WHEN e.video='4K' THEN 1 ELSE 0 END) AS has_4k,
                        MAX(CASE WHEN e.kind='kauf' THEN 1 ELSE 0 END) AS owned,
                        MAX(CASE WHEN e.kind!='leihe' THEN 1 ELSE 0 END) AS besitz,
                        MAX(CASE WHEN e.kind='leihe' THEN 1 ELSE 0 END) AS geliehen
                 FROM movies m LEFT JOIN editions e ON e.movie_id = m.id"""
        where, args = [], []
        if q:
            where.append("(m.title LIKE ? OR m.original_title LIKE ? OR m.director LIKE ? OR m.cast LIKE ?)")
            args += [f"%{q}%"] * 4
        if genre:
            where.append("m.genres LIKE ?")
            args.append(f'%"{genre}"%')
        if bild == "4k":                                        # zusammen mit einer Quelle: dieselbe Version
            where.append("m.id IN (SELECT movie_id FROM editions WHERE video='4K' AND kind!='leihe'"
                         + (" AND source=?)" if source else ")"))
            args += [source] if source else []
        elif source:
            where.append("m.id IN (SELECT movie_id FROM editions WHERE source=?)")
            args.append(source)
        if only_owned:
            where.append("m.id IN (SELECT movie_id FROM editions WHERE kind!='leihe')")
        if tag:
            where.append("m.id IN (SELECT movie_id FROM movie_tags WHERE tag_id=?)")
            args.append(tag)
        if media in ("movie", "tv"):
            where.append("m.media=?")
            args.append(media)
        if reihe:
            where.append("(m.id IN (SELECT movie_id FROM reihe_movies WHERE reihe_id=?) OR m.collection_id IN "
                         "(SELECT tmdb_id FROM reihen WHERE id=? AND kind='tmdb'))")
            args += [reihe, reihe]
        cond = {
            "ungesehen": f"NOT EXISTS (SELECT 1 {pm} AND pm.watched=1)",
            "gesehen": f"(SELECT COUNT(*) {pm} AND pm.watched=1)={len(self.view())}",
            "unbewertet": f"(SELECT COUNT(pm.stars) {pm})<{len(self.view())}",
            "sterne3": f"(SELECT MIN(pm.stars) {pm})>=6 AND (SELECT COUNT(pm.stars) {pm})={len(self.view())}",
            "sterne4": f"(SELECT MIN(pm.stars) {pm})>=8 AND (SELECT COUNT(pm.stars) {pm})={len(self.view())}",
            "nicht": f"EXISTS (SELECT 1 {pm} AND pm.not_for_me=1)",
        }.get(status)
        if cond:
            where.append(cond)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " GROUP BY m.id ORDER BY " + {
            "title": "m.title COLLATE NOCASE",
            "year": "m.year DESC, m.title",
            "rating": "m.rating DESC",
            "imdb": "CAST(json_extract(m.omdb, '$.imdb') AS REAL) DESC NULLS LAST, m.rating DESC",
            "stars": f"(SELECT COUNT(pm.stars) {pm}) DESC, (SELECT MIN(pm.stars) {pm}) DESC, "
                     f"(SELECT SUM(pm.stars) {pm}) DESC, m.title COLLATE NOCASE",
            "lange": f"(SELECT MIN(pm.watched) {pm} AND pm.watched=1) DESC, "
                     f"COALESCE((SELECT MAX(pm.watched_at) {pm}), '') ASC, m.title COLLATE NOCASE",
            "runtime": "m.runtime DESC",
            "tagged": "(SELECT MAX(added_at) FROM movie_tags WHERE movie_id=m.id AND tag_id=?) DESC",
        }.get(sort, "m.added_at DESC")
        if sort == "tagged":
            args.append(tag)
        if limit:
            sql += f" LIMIT {int(limit)}"
        with self.conn() as c:
            out = []
            for row in c.execute(sql, args):
                m = _movie(row)
                m["sources"] = [s for s in (row["sources"] or "").split(",") if s]
                m["has_4k"] = bool(row["has_4k"])
                m["besitz"] = bool(row["besitz"])
                m["nur_leihe"] = bool(row["geliehen"]) and not m["besitz"]
                out.append(m)
        return self.personal(out) if out else out

    def genres(self) -> list[str]:
        found = set()
        with self.conn() as c:
            for (g,) in c.execute("SELECT genres FROM movies"):
                found.update(json.loads(g or "[]"))
        return sorted(found)

    # ---------- Reihen & Universen ----------
    def set_collection(self, movie_id: int, collection_id: int | None, name: str | None) -> None:
        with self.conn() as c:
            c.execute("UPDATE movies SET collection_id=?, collection_name=COALESCE(?, collection_name) WHERE id=?",
                      (collection_id or 0, name, movie_id))   # 0 = geprüft, gehört zu keiner Reihe

    def movies_without_keywords(self) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT id, tmdb_id, media FROM movies WHERE keywords IS NULL AND tmdb_id IS NOT NULL")]

    def set_keywords(self, movie_id: int, words: list[str]) -> None:
        with self.conn() as c:
            c.execute("UPDATE movies SET keywords=? WHERE id=?", (json.dumps(words), movie_id))

    def pool(self) -> list[dict]:
        """Alle gekauften Titel mit Ausgaben und Kategorien – Grundlage der Vorschläge."""
        movies = [m for m in self.list_movies(only_owned=True) if m["owned"]]
        by_id = {m["id"]: m for m in movies}
        for m in movies:
            m["editions"], m["tag_ids"] = [], []
        with self.conn() as c:
            for e in c.execute("SELECT * FROM editions ORDER BY id"):
                if e["movie_id"] in by_id:
                    by_id[e["movie_id"]]["editions"].append(dict(e))
            for mid, tid in c.execute("SELECT movie_id, tag_id FROM movie_tags"):
                if mid in by_id:
                    by_id[mid]["tag_ids"].append(tid)
        return movies

    def movies_without_collection_id(self) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT id, tmdb_id FROM movies WHERE media='movie' AND tmdb_id IS NOT NULL "
                "AND collection_name IS NOT NULL AND collection_id IS NULL")]

    def collection_ids(self) -> list[tuple[int, str]]:
        with self.conn() as c:
            return [(r[0], r[1]) for r in c.execute(
                "SELECT collection_id, MAX(collection_name) FROM movies WHERE collection_id > 0 GROUP BY collection_id")]

    def ensure_tmdb_reihe(self, tmdb_id: int, name: str) -> int:
        with self.conn() as c:
            row = c.execute("SELECT id FROM reihen WHERE tmdb_id=?", (tmdb_id,)).fetchone()
            if row:
                return row[0]
            return c.execute("INSERT INTO reihen (kind, tmdb_id, name, created_at) VALUES ('tmdb',?,?,?)",
                             (tmdb_id, name or f"Reihe {tmdb_id}", now())).lastrowid

    def set_reihe_tmdb(self, reihe_id: int, data: dict) -> None:
        with self.conn() as c:
            c.execute("""UPDATE reihen SET name=COALESCE(?, name), overview=?, poster_path=?, backdrop_path=?,
                         parts=?, fetched_at=? WHERE id=?""",
                      (data.get("name"), data.get("overview"), data.get("poster_path"), data.get("backdrop_path"),
                       json.dumps(data.get("parts") or []), now(), reihe_id))

    def add_reihe(self, name: str) -> int | None:
        name = name.strip()[:60]
        if not name:
            return None
        with self.conn() as c:
            row = c.execute("SELECT id FROM reihen WHERE kind='eigen' AND name=? COLLATE NOCASE", (name,)).fetchone()
            if row:
                return row[0]
            return c.execute("INSERT INTO reihen (kind, name, created_at) VALUES ('eigen',?,?)",
                             (name, now())).lastrowid

    def update_reihe(self, reihe_id: int, name: str | None = None, sort: str | None = None) -> None:
        with self.conn() as c:
            if name and name.strip():
                c.execute("UPDATE reihen SET name=? WHERE id=? AND kind='eigen'", (name.strip()[:60], reihe_id))
            if sort in ("year", "manual"):
                c.execute("UPDATE reihen SET sort=? WHERE id=?", (sort, reihe_id))

    def set_reihe_cover(self, reihe_id: int, cover: str | None) -> None:
        with self.conn() as c:
            c.execute("UPDATE reihen SET cover=? WHERE id=?", (cover, reihe_id))

    def delete_reihe(self, reihe_id: int) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM reihen WHERE id=? AND kind='eigen'", (reihe_id,))

    def reihe(self, reihe_id: int) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM reihen WHERE id=?", (reihe_id,)).fetchone()
        return _reihe(row) if row else None

    def reihen(self) -> list[dict]:
        """Alle Reihen mit mindestens einem eigenen Titel (eigene Universen immer). Leihen zählen nicht als Besitz."""
        with self.conn() as c:
            rows = [_reihe(r) for r in c.execute("SELECT * FROM reihen ORDER BY kind='tmdb', name COLLATE NOCASE")]
            for r in rows:
                if r["kind"] == "tmdb":
                    q = ("SELECT poster_path FROM movies WHERE collection_id=? AND id IN "
                         "(SELECT movie_id FROM editions WHERE kind!='leihe') ORDER BY year", (r["tmdb_id"],))
                else:
                    q = ("SELECT m.poster_path FROM reihe_movies rm JOIN movies m ON m.id=rm.movie_id "
                         "WHERE rm.reihe_id=? ORDER BY " + ("rm.position" if r["sort"] == "manual" else "m.year"),
                         (r["id"],))
                posters = [p[0] for p in c.execute(*q)]
                r["count"], r["posters"] = len(posters), [p for p in posters if p][:3]
        return [r for r in rows if r["kind"] == "eigen" or r["count"]]

    def reihe_for_movie(self, movie: dict) -> dict | None:
        if not movie.get("collection_id"):
            return None
        with self.conn() as c:
            row = c.execute("SELECT * FROM reihen WHERE tmdb_id=?", (movie["collection_id"],)).fetchone()
        return _reihe(row) if row else None

    def universes_for_movie(self, movie_id: int) -> list[int]:
        with self.conn() as c:
            return [r[0] for r in c.execute("SELECT reihe_id FROM reihe_movies WHERE movie_id=?", (movie_id,))]

    def add_to_reihe(self, reihe_id: int, movie_ids: list[int]) -> int:
        added = 0
        with self.conn() as c:
            if not c.execute("SELECT 1 FROM reihen WHERE id=? AND kind='eigen'", (reihe_id,)).fetchone():
                return 0
            pos = c.execute("SELECT COALESCE(MAX(position), 0) FROM reihe_movies WHERE reihe_id=?",
                            (reihe_id,)).fetchone()[0]
            for mid in movie_ids:
                pos += 1
                added += c.execute("INSERT OR IGNORE INTO reihe_movies (reihe_id, movie_id, position) "
                                   "SELECT ?, id, ? FROM movies WHERE id=?", (reihe_id, pos, mid)).rowcount
        return added

    def remove_from_reihe(self, reihe_id: int, movie_id: int) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM reihe_movies WHERE reihe_id=? AND movie_id=?", (reihe_id, movie_id))

    def move_in_reihe(self, reihe_id: int, movie_id: int, step: int) -> None:
        """Verschiebt einen Titel um eine Stelle (step -1 = nach vorn) und schaltet auf eigene Reihenfolge."""
        with self.conn() as c:
            order = [r[0] for r in c.execute(
                "SELECT rm.movie_id FROM reihe_movies rm JOIN movies m ON m.id=rm.movie_id WHERE rm.reihe_id=? "
                "ORDER BY " + ("rm.position" if self._sort(c, reihe_id) == "manual" else "m.year, m.title"),
                (reihe_id,))]
            if movie_id not in order:
                return
            i = order.index(movie_id)
            j = max(0, min(len(order) - 1, i + step))
            order.insert(j, order.pop(i))
            for pos, mid in enumerate(order, 1):
                c.execute("UPDATE reihe_movies SET position=? WHERE reihe_id=? AND movie_id=?", (pos, reihe_id, mid))
            c.execute("UPDATE reihen SET sort='manual' WHERE id=?", (reihe_id,))

    @staticmethod
    def _sort(c, reihe_id: int) -> str:
        row = c.execute("SELECT sort FROM reihen WHERE id=?", (reihe_id,)).fetchone()
        return row[0] if row else "year"

    def reihe_members(self, reihe: dict) -> list[dict]:
        movies = self.list_movies(reihe=reihe["id"], sort="year")
        if reihe["kind"] == "eigen" and reihe["sort"] == "manual":
            with self.conn() as c:
                pos = dict(c.execute("SELECT movie_id, position FROM reihe_movies WHERE reihe_id=?", (reihe["id"],)))
            movies.sort(key=lambda m: pos.get(m["id"], 0))
        else:
            movies.sort(key=lambda m: (m.get("year") or 9999, m["title"]))
        return movies

    def search_any(self, q: str, limit: int = 60) -> list[dict]:
        """Für Universen: Filme und Serien, auch über Originaltitel und Inhaltsangabe (findet z. B. Ableger)."""
        like = f"%{q}%"
        with self.conn() as c:
            ids = [r[0] for r in c.execute(
                """SELECT id FROM movies WHERE title LIKE ? OR original_title LIKE ? OR overview LIKE ?
                   ORDER BY (title LIKE ? OR original_title LIKE ?) DESC, year, title LIMIT ?""",
                (like, like, like, like, like, int(limit)))]
        if not ids:
            return []
        by_id = {m["id"]: m for m in self.list_movies(sort="title") if m["id"] in set(ids)}
        return [by_id[i] for i in ids if i in by_id]

    def grouping(self) -> dict[int, dict]:
        """Film-ID → Reihe für die zusammengefasste Sammlung. Eigene Universen gehen TMDB-Reihen vor."""
        out: dict[int, dict] = {}
        with self.conn() as c:
            reihen = {r["id"]: _reihe(r) for r in c.execute("SELECT * FROM reihen")}
            for rid, mid in c.execute("SELECT rm.reihe_id, rm.movie_id FROM reihe_movies rm "
                                      "JOIN reihen r ON r.id=rm.reihe_id ORDER BY r.created_at, r.id"):
                out.setdefault(mid, reihen[rid])
            by_tmdb = {r["tmdb_id"]: r for r in reihen.values() if r["kind"] == "tmdb"}
            for mid, cid in c.execute("SELECT id, collection_id FROM movies WHERE collection_id > 0"):
                if cid in by_tmdb:
                    out.setdefault(mid, by_tmdb[cid])
        return out

    # ---------- Kategorien ----------
    def tags(self) -> list[dict]:
        with self.conn() as c:
            rows = [dict(r) for r in c.execute(
                f"""SELECT t.*, p.name AS profil, (SELECT COUNT(*) FROM movie_tags mt WHERE mt.tag_id=t.id) AS count
                   FROM tags t JOIN profiles p ON p.id=t.profile_id WHERE p.id IN ({",".join(map(str, self.view()))})
                   ORDER BY p.id, t.position, t.name""")]
        for r in rows:                                   # auch schon gespeicherte, ungültige Farben entschärfen
            r["color"] = safe_color(r.get("color")) or TAG_COLORS[0]
        return rows

    def add_tag(self, name: str, color: str | None = None, on_home: bool = False,
                profile_id: int | None = None) -> int | None:
        pid = profile_id or self.view()[0]
        name = name.strip()[:40]
        if not name:
            return None
        with self.conn() as c:
            n = c.execute("SELECT COUNT(*), COALESCE(MAX(position),0) FROM tags WHERE profile_id=?", (pid,)).fetchone()
            color = safe_color(color) or TAG_COLORS[n[0] % len(TAG_COLORS)]
            try:
                return c.execute("INSERT INTO tags (profile_id, name, color, on_home, position) VALUES (?,?,?,?,?)",
                                 (pid, name, color, int(on_home), n[1] + 1)).lastrowid
            except sqlite3.IntegrityError:
                return c.execute("SELECT id FROM tags WHERE name=? AND profile_id=?", (name, pid)).fetchone()[0]

    def update_tag(self, tag_id: int, name: str, color: str, on_home: bool) -> None:
        color = safe_color(color) or TAG_COLORS[0]
        with self.conn() as c:
            try:
                c.execute("UPDATE tags SET name=?, color=?, on_home=? WHERE id=?",
                          (name.strip()[:40] or "Ohne Namen", color, int(on_home), tag_id))
            except sqlite3.IntegrityError:
                c.execute("UPDATE tags SET color=?, on_home=? WHERE id=?", (color, int(on_home), tag_id))

    def delete_tag(self, tag_id: int) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM tags WHERE id=?", (tag_id,))

    def toggle_tag(self, movie_id: int, tag_id: int) -> None:
        with self.conn() as c:
            if c.execute("DELETE FROM movie_tags WHERE movie_id=? AND tag_id=?", (movie_id, tag_id)).rowcount == 0:
                c.execute("INSERT OR IGNORE INTO movie_tags VALUES (?,?,?)", (movie_id, tag_id, now()))

    # ---------- Import ----------
    def add_import(self, item: dict) -> int | None:
        """Neue Position aus einem Beleg. Gibt None zurück, wenn sie schon bekannt ist."""
        with self.conn() as c:
            try:
                return c.execute(
                    """INSERT INTO imports (provider, order_id, store_id, raw_title, title, media, kind, price,
                       purchase_date, artwork, disc, source, message_id, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (item["provider"], item.get("order_id"), item.get("store_id"), item["raw_title"],
                     item["title"], item.get("media", "movie"), item.get("kind", "offen"), item.get("price"),
                     item.get("purchase_date"), item.get("artwork"), item.get("disc"), item.get("source", "mail"),
                     item.get("message_id"), now())).lastrowid
            except sqlite3.IntegrityError:
                return None

    def get_import(self, import_id: int) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM imports WHERE id=?", (import_id,)).fetchone()
            return dict(row) if row else None

    def list_imports(self, status: str = "pending", limit: int = 500) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM imports WHERE status=? ORDER BY purchase_date DESC, id DESC LIMIT ?", (status, limit))]

    def import_counts(self) -> dict:
        with self.conn() as c:
            return {r["status"]: r["n"] for r in c.execute("SELECT status, COUNT(*) AS n FROM imports GROUP BY status")}

    IMPORT_FIELDS = {"status", "tmdb_id", "match_title", "match_year", "match_poster", "confidence",
                     "movie_id", "note", "kind", "match_media"}

    def update_import(self, import_id: int, **fields) -> None:
        fields = {k: v for k, v in fields.items() if k in self.IMPORT_FIELDS}
        if not fields:
            return
        with self.conn() as c:
            c.execute(f"UPDATE imports SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?",
                      (*fields.values(), import_id))

    def edition_exists(self, provider: str, order_id: str | None, store_id: str | None) -> bool:
        if not order_id:
            return False
        with self.conn() as c:
            return c.execute("SELECT 1 FROM editions WHERE source=? AND order_id=? AND COALESCE(store_id,'')=COALESCE(?,'')",
                             (provider, order_id, store_id)).fetchone() is not None

    def message_seen(self, message_id: str) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM seen_messages WHERE message_id=?", (message_id,)).fetchone() is not None

    def mark_seen(self, message_id: str, mailbox: str = "") -> None:
        with self.conn() as c:
            c.execute("INSERT OR IGNORE INTO seen_messages VALUES (?,?,?)", (message_id, mailbox, now()))

    def meta_get(self, key: str, default=None):
        with self.conn() as c:
            row = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def meta_set(self, key: str, value) -> None:
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, None if value is None else str(value)))

    # ---------- Ausgaben ----------
    def add_edition(self, movie_id: int, data: dict) -> int:
        with self.conn() as c:
            cur = c.execute(
                """INSERT INTO editions (movie_id, source, kind, purchase_date, price, order_id, store_id,
                   video, hdr, audio, cut, steelbook, deep_link, note, created_at, ean, season, est_price, est_source)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    movie_id, data.get("source", "other"), data.get("kind", "kauf"),
                    data.get("purchase_date") or None, data.get("price"), data.get("order_id") or None,
                    data.get("store_id") or None, data.get("video") or None, data.get("hdr") or None,
                    data.get("audio") or None, data.get("cut") or None, int(bool(data.get("steelbook"))),
                    data.get("deep_link") or None, data.get("note") or None, now(), data.get("ean") or None,
                    (str(data.get("season")).strip()[:20] or None) if data.get("season") else None,
                    data.get("est_price"), data.get("est_source") or None,
                ),
            )
            c.execute("UPDATE movies SET updated_at=? WHERE id=?", (now(), movie_id))
            return cur.lastrowid

    EDITABLE = ("source", "kind", "purchase_date", "price", "order_id", "store_id", "video", "hdr",
                "audio", "cut", "steelbook", "deep_link", "note", "ean", "season")

    def get_edition(self, edition_id: int) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM editions WHERE id=?", (edition_id,)).fetchone()
            return dict(r) if r else None

    def edition_movie(self, edition_id: int) -> int | None:
        with self.conn() as c:
            r = c.execute("SELECT movie_id FROM editions WHERE id=?", (edition_id,)).fetchone()
            return r["movie_id"] if r else None

    def find_ean(self, ean: str) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT e.id, e.movie_id, e.source, m.title FROM editions e JOIN movies m ON m.id=e.movie_id "
                          "WHERE e.ean=?", (ean,)).fetchone()
            return dict(r) if r else None

    def update_edition(self, edition_id: int, data: dict) -> None:
        values = {k: (data.get(k) if data.get(k) not in ("",) else None) for k in self.EDITABLE if k in data}
        if "steelbook" in values:
            values["steelbook"] = int(bool(values["steelbook"]))
        if not values:
            return
        with self.conn() as c:
            c.execute(f"UPDATE editions SET {', '.join(f'{k}=?' for k in values)} WHERE id=?",
                      (*values.values(), edition_id))
            c.execute("UPDATE movies SET updated_at=? WHERE id=(SELECT movie_id FROM editions WHERE id=?)",
                      (now(), edition_id))

    def set_estimate(self, edition_id: int, price: float | None, source: str | None) -> bool:
        with self.conn() as c:
            return c.execute("UPDATE editions SET est_price=?, est_source=? WHERE id=?",
                             (price, source if price is not None else None, edition_id)).rowcount > 0

    def delete_edition(self, edition_id: int) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM editions WHERE id=?", (edition_id,))

    # ---------- Auswertung ----------
    def stats(self) -> dict:
        ids = ",".join(str(i) for i in self.view())
        with self.conn() as c:
            one = lambda sql, *a: c.execute(sql, a).fetchone()[0]
            owned = ("SELECT DISTINCT e.movie_id FROM editions e JOIN movies m ON m.id=e.movie_id "
                     "WHERE e.kind!='leihe' AND m.media='movie'")
            owned_tv = ("SELECT DISTINCT e.movie_id FROM editions e JOIN movies m ON m.id=e.movie_id "
                        "WHERE e.kind!='leihe' AND m.media='tv'")
            latest = c.execute(
                """SELECT m.id, m.title, e.source FROM editions e JOIN movies m ON m.id=e.movie_id
                   WHERE e.kind!='leihe' ORDER BY COALESCE(e.purchase_date, e.created_at) DESC,
                   e.id DESC LIMIT 1""").fetchone()
            return {
                "movies": one(f"SELECT COUNT(*) FROM ({owned})"),
                "series": one(f"SELECT COUNT(*) FROM ({owned_tv})"),
                "apple": one("SELECT COUNT(DISTINCT movie_id) FROM editions WHERE source='apple' AND kind!='leihe'"),
                "amazon": one("SELECT COUNT(DISTINCT movie_id) FROM editions WHERE source='amazon' AND kind!='leihe'"),
                "physical": one("SELECT COUNT(DISTINCT movie_id) FROM editions WHERE source IN ('uhd','bluray','dvd','vhs')"),
                "uhd": one("SELECT COUNT(DISTINCT movie_id) FROM editions WHERE video='4K' AND kind!='leihe'"),
                "unwatched": one(f"SELECT COUNT(*) FROM movies WHERE id IN ({owned}) AND id NOT IN (SELECT movie_id "
                                 f"FROM profile_movies WHERE watched=1 AND profile_id IN ({ids}))"),
                "pending": one("SELECT COUNT(*) FROM imports WHERE status='pending'")
                           + one("SELECT COUNT(*) FROM editions WHERE kind='offen'"),
                "value": round(one("SELECT COALESCE(SUM(price),0) FROM editions WHERE kind!='leihe'"), 2),
                "value_estimated": round(one("SELECT COALESCE(SUM(est_price),0) FROM editions "
                                             "WHERE kind!='leihe' AND price IS NULL"), 2),
                "value_total": round(one("SELECT COALESCE(SUM(COALESCE(price, est_price)),0) FROM editions "
                                         "WHERE kind!='leihe'"), 2),
                "est_researched": one("SELECT COUNT(*) FROM editions WHERE kind!='leihe' AND price IS NULL "
                                      "AND est_source='recherche'"),
                "est_guideline": one("SELECT COUNT(*) FROM editions WHERE kind!='leihe' AND price IS NULL "
                                     "AND est_price IS NOT NULL AND COALESCE(est_source,'')!='recherche'"),
                "sources": [{"key": k, "label": v, "count": n} for k, v in SOURCES.items()
                            for n in [one("SELECT COUNT(DISTINCT movie_id) FROM editions WHERE source=? "
                                          "AND kind!='leihe'", k)] if n and k != "other"],
                "latest_title": latest["title"] if latest else None,
                "latest_source": SOURCES.get(latest["source"]) if latest else None,
                "latest_id": latest["id"] if latest else None,
            }

    def export(self) -> dict:
        with self.conn() as c:
            seen = {r[0] for r in c.execute("SELECT movie_id FROM profile_movies WHERE watched=1 AND profile_id="
                                            "(SELECT MIN(id) FROM profiles)")}
            return {
                "app": "cinema_os",
                "schema_version": SCHEMA_VERSION,
                "exported_at": now(),
                **self.export_wishes(c),
                "movies": [{**_movie(r), "watched": int(r["id"] in seen)}        # „watched“ = erstes Profil, für ältere Versionen
                           for r in c.execute("SELECT * FROM movies ORDER BY id")],
                "profiles": [dict(r) for r in c.execute("SELECT * FROM profiles ORDER BY id")],
                "profile_movies": [dict(r) for r in c.execute("SELECT * FROM profile_movies ORDER BY profile_id, movie_id")],
                "editions": [dict(r) for r in c.execute("SELECT * FROM editions ORDER BY id")],
                "tags": [dict(r) for r in c.execute("SELECT * FROM tags ORDER BY position")],
                "movie_tags": [dict(r) for r in c.execute("SELECT * FROM movie_tags")],
                "reihen": [dict(r) for r in c.execute(
                    "SELECT id, name, sort, overview FROM reihen WHERE kind='eigen' ORDER BY id")],
                "reihe_movies": [dict(r) for r in c.execute(
                    "SELECT rm.* FROM reihe_movies rm JOIN reihen r ON r.id=rm.reihe_id WHERE r.kind='eigen'")],
            }

    def import_data(self, payload: dict) -> int:
        """Spielt einen Export ein. Vorhandene Filme (gleiche TMDB-ID) werden übersprungen."""
        people = self._import_profiles(payload.get("profiles") or [])
        first = self.profiles()[0]["id"]
        id_map, added, restore = {}, 0, []
        for m in payload.get("movies", []):
            before = self.find_by_tmdb(m.get("tmdb_id"), m.get("media") or "movie") or \
                (None if m.get("tmdb_id") else self.find_by_title(m))
            id_map[m["id"]] = before or self.add_movie(m)
            added += 0 if before else 1
            restore.append((id_map[m["id"]], m, not before))
        groups: dict[int, list[dict]] = {}
        for e in payload.get("editions", []):
            if e["movie_id"] in id_map:
                groups.setdefault(id_map[e["movie_id"]], []).append(e)
        for movie_id, eds in groups.items():
            for e in self._missing_editions(movie_id, eds):
                eid = self.add_edition(movie_id, e)
                if e.get("created_at"):
                    with self.conn() as c:
                        c.execute("UPDATE editions SET created_at=? WHERE id=?", (str(e["created_at"]), eid))
        with self.conn() as c:
            for movie_id, m, new in restore:
                if m.get("watched") and not people:            # Sicherung von vor 0.7 kennt keine Profile
                    self._merge(c, {"profile_id": first, "movie_id": movie_id, "watched": 1})
                if new:
                    c.execute("UPDATE movies SET added_at=COALESCE(?, added_at), omdb=? WHERE id=?",
                              (m.get("added_at"), json.dumps(m["omdb"]) if m.get("omdb") else None, movie_id))
            for r in payload.get("profile_movies", []):
                if r["profile_id"] in people and r["movie_id"] in id_map:
                    self._merge(c, {**r, "profile_id": people[r["profile_id"]], "movie_id": id_map[r["movie_id"]]})
        tag_map = {t["id"]: self.add_tag(t["name"], t.get("color"), t.get("on_home"),
                                         people.get(t.get("profile_id"), first)) for t in payload.get("tags", [])}
        with self.conn() as c:
            for mt in payload.get("movie_tags", []):
                if mt["movie_id"] in id_map and tag_map.get(mt["tag_id"]):
                    c.execute("INSERT OR IGNORE INTO movie_tags VALUES (?,?,?)",
                              (id_map[mt["movie_id"]], tag_map[mt["tag_id"]], mt.get("added_at") or now()))
        self.import_wishes(payload, people, id_map)
        reihe_map = {}
        for r in payload.get("reihen", []):
            rid = self.add_reihe(str(r.get("name") or ""))
            if rid:
                reihe_map[r["id"]] = rid
                self.update_reihe(rid, sort=r.get("sort"))
        for rm in sorted(payload.get("reihe_movies", []), key=lambda x: x.get("position") or 0):
            if rm["movie_id"] in id_map and reihe_map.get(rm["reihe_id"]):
                self.add_to_reihe(reihe_map[rm["reihe_id"]], [id_map[rm["movie_id"]]])
        return added

    def find_by_tmdb(self, tmdb_id, media: str = "movie") -> int | None:
        if not tmdb_id:
            return None
        with self.conn() as c:
            row = c.execute("SELECT id FROM movies WHERE tmdb_id=? AND media=?",
                            (tmdb_id, "tv" if media == "tv" else "movie")).fetchone()
            return row["id"] if row else None

    def set_omdb(self, movie_id: int, imdb_id: str | None, data: dict | None) -> None:
        with self.conn() as c:
            c.execute("UPDATE movies SET imdb_id=COALESCE(?, imdb_id), omdb=? WHERE id=?",
                      (imdb_id, json.dumps(data) if data is not None else None, movie_id))

    def find_by_title(self, m: dict) -> int | None:
        with self.conn() as c:
            row = c.execute("SELECT id FROM movies WHERE tmdb_id IS NULL AND title=? AND COALESCE(year,0)=?",
                            (m.get("title"), m.get("year") or 0)).fetchone()
            return row["id"] if row else None

    def _import_profiles(self, wanted: list[dict]) -> dict[int, int]:
        """Profile einer Sicherung den vorhandenen zuordnen (gleicher Name), fehlende anlegen."""
        have, out = self.profiles(), {}
        with self.conn() as c:
            unused = not c.execute("SELECT 1 FROM profile_movies").fetchone() \
                and not c.execute("SELECT 1 FROM movie_tags").fetchone()
        if wanted and len(have) == 1 and unused and have[0]["name"] == profiles.DEFAULT_NAME:
            self.update_profile(have[0]["id"], str(wanted[0]["name"]), str(wanted[0].get("color") or have[0]["color"]))
        for p in wanted:
            match = next((h for h in self.profiles() if h["name"].lower() == str(p["name"]).lower()), None)
            pid = match["id"] if match else self.add_profile(str(p["name"]), p.get("color"))
            if pid:
                out[p["id"]] = pid
        return out

    def _missing_editions(self, movie_id: int, wanted: list[dict]) -> list[dict]:
        """Ausgaben aus einer Sicherung, die es beim Film noch nicht gibt.

        Jede vorhandene Ausgabe deckt genau eine aus der Sicherung ab: zuerst die identische, dann eine mit gleicher
        Quelle, Bestellnummer und Staffel (z. B. inzwischen um Ton ergänzt). So bleiben Mehrfachkäufe erhalten und
        erneutes Einspielen erzeugt keine Dubletten."""
        def loose(e):
            return e.get("source") or "other", e.get("order_id") or "", str(e.get("season") or "")

        def exact(e):
            return (*loose(e), int(bool(e.get("steelbook"))),
                    *(e.get(k) or "" for k in ("kind", "cut", "video", "hdr", "audio", "ean", "note", "store_id")))

        with self.conn() as c:
            have = [dict(r) for r in c.execute("SELECT * FROM editions WHERE movie_id=?", (movie_id,))]
        for key in (exact, loose):
            rest = []
            for e in wanted:
                hit = next((h for h in have if key(h) == key(e)), None)
                if hit:
                    have.remove(hit)
                else:
                    rest.append(e)
            wanted = rest
        return wanted


def _reihe(row) -> dict:
    r = dict(row)
    try:
        r["parts"] = json.loads(r["parts"]) if r.get("parts") else []
    except ValueError:
        r["parts"] = []
    return r


def _words(data: dict) -> str | None:
    words = data.get("keywords")
    return json.dumps([str(w) for w in words]) if isinstance(words, list) else None


def _movie(row) -> dict:
    m = dict(row)
    if "keywords" in m:
        m["keywords"] = json.loads(m["keywords"]) if m["keywords"] else None
    m["genres"] = json.loads(m.get("genres") or "[]")
    m["cast"] = json.loads(m.get("cast") or "[]")
    try:
        m["omdb"] = json.loads(m["omdb"]) if m.get("omdb") else None
    except ValueError:
        m["omdb"] = None
    m.setdefault("media", "movie")
    return m
