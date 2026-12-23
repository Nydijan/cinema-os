"""Profile: Sterne, „Gesehen“ und Kategorien gehören einer Person, die Filme und Ausgaben allen gemeinsam.

Wer gerade schaut („Sicht“), steht pro Anfrage in einer ContextVar: eine Profil-ID oder mehrere („Beide“).
Ohne Angabe (Hintergrundaufgaben, Sensoren) gilt das erste Profil."""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone, timedelta
from pathlib import Path

SICHT: ContextVar[tuple[int, ...] | None] = ContextVar("cinema_sicht", default=None)
DEFAULT_NAME = "Ich"
PROFILE_COLORS = ["#e8b04a", "#39b8e6", "#e0609a", "#5cc98a", "#8a7cf0", "#e8734a"]
MODES = ("neu", "profil", "geteilt", "gesperrt")
HEX_RE = re.compile(r"#[0-9a-fA-F]{6}")
SKIPS = ("ungesehen", "unklar")

SCHEMA = """
CREATE TABLE IF NOT EXISTS profiles (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT NOT NULL DEFAULT '#e8b04a',
    created_at TEXT NOT NULL
);
-- Home-Assistant-Konten, die Cinema OS schon einmal geöffnet haben
CREATE TABLE IF NOT EXISTS accounts (
    user_id TEXT PRIMARY KEY,
    name TEXT,
    profile_id INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
    mode TEXT NOT NULL DEFAULT 'neu',
    seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    name TEXT NOT NULL COLLATE NOCASE,
    color TEXT NOT NULL DEFAULT '#e8b04a',
    on_home INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL DEFAULT 0,
    UNIQUE (profile_id, name)
);
-- stars in halben Sternen (1–10)
CREATE TABLE IF NOT EXISTS profile_movies (
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    stars INTEGER CHECK (stars BETWEEN 1 AND 10),
    watched INTEGER NOT NULL DEFAULT 0,
    watched_at TEXT,
    not_for_me INTEGER NOT NULL DEFAULT 0,
    skipped TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (profile_id, movie_id)
);
CREATE INDEX IF NOT EXISTS idx_profile_movies_movie ON profile_movies(movie_id);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def migrate_v6(path: Path) -> None:
    """Schema 5 → 6: Kategorien und „Gesehen“ gehen an das erste Profil. Alles oder nichts."""
    c = sqlite3.connect(path, isolation_level=None)
    try:
        cols = {r[1] for r in c.execute("PRAGMA table_info(tags)")}
        if not cols or "profile_id" in cols:
            return
        c.execute("PRAGMA foreign_keys = OFF")
        c.execute("BEGIN IMMEDIATE")
        c.execute("ALTER TABLE tags RENAME TO tags_v5")
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                c.execute(stmt)
        c.execute("INSERT INTO profiles (id, name, color, created_at) VALUES (1,?,?,?)",
                  (DEFAULT_NAME, PROFILE_COLORS[0], now()))
        c.execute("INSERT INTO tags (id, profile_id, name, color, on_home, position) "
                  "SELECT id, 1, name, color, on_home, position FROM tags_v5")
        # Umbenennen zieht den Verweis in movie_tags mit – deshalb auch diese Tabelle neu aufbauen
        c.execute("CREATE TABLE movie_tags_v6 (movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE, "
                  "tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE, added_at TEXT NOT NULL, "
                  "PRIMARY KEY (movie_id, tag_id))")
        c.execute("INSERT INTO movie_tags_v6 SELECT movie_id, tag_id, added_at FROM movie_tags")
        c.execute("DROP TABLE movie_tags")
        c.execute("ALTER TABLE movie_tags_v6 RENAME TO movie_tags")
        c.execute("DROP TABLE tags_v5")
        c.execute("INSERT INTO profile_movies (profile_id, movie_id, watched, updated_at) "
                  "SELECT 1, id, 1, updated_at FROM movies WHERE watched=1")
        bad = c.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise RuntimeError(f"Fremdschlüssel nach Migration fehlerhaft: {bad[:3]}")
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.close()


class ProfileStore:
    """Teil von Database: alles, was einer Person gehört."""

    # ---------- Profile ----------
    def _ensure_profile(self, c) -> None:
        if not c.execute("SELECT 1 FROM profiles").fetchone():
            c.execute("INSERT INTO profiles (name, color, created_at) VALUES (?,?,?)",
                      (DEFAULT_NAME, PROFILE_COLORS[0], now()))

    def profiles(self) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM profiles ORDER BY id")]

    def view(self) -> tuple[int, ...]:
        """Profil-IDs der aktuellen Sicht (nie leer)."""
        ids = [p["id"] for p in self.profiles()]
        chosen = tuple(i for i in (SICHT.get() or ()) if i in ids)
        return chosen or (ids[0],)

    @contextmanager
    def as_profile(self, *ids: int):
        token = SICHT.set(ids or None)
        try:
            yield
        finally:
            SICHT.reset(token)

    def add_profile(self, name: str, color: str | None = None) -> int | None:
        name = name.strip()[:30]
        if not name or name.lower() == "beide":
            return None
        with self.conn() as c:
            n = c.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
            color = color if color and HEX_RE.fullmatch(color) else PROFILE_COLORS[n % len(PROFILE_COLORS)]
            try:
                return c.execute("INSERT INTO profiles (name, color, created_at) VALUES (?,?,?)",
                                 (name, color, now())).lastrowid
            except sqlite3.IntegrityError:
                return None

    def update_profile(self, profile_id: int, name: str, color: str) -> bool:
        name = name.strip()[:30]
        if not name or name.lower() == "beide" or not HEX_RE.fullmatch(color or ""):
            return False
        with self.conn() as c:
            try:
                return c.execute("UPDATE profiles SET name=?, color=? WHERE id=?", (name, color, profile_id)).rowcount > 0
            except sqlite3.IntegrityError:
                return False

    def delete_profile(self, profile_id: int) -> bool:
        with self.conn() as c:
            if c.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] < 2:
                return False
            c.execute("UPDATE accounts SET mode='neu' WHERE profile_id=?", (profile_id,))
            return c.execute("DELETE FROM profiles WHERE id=?", (profile_id,)).rowcount > 0

    # ---------- Home-Assistant-Konten ----------
    def accounts(self) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM accounts ORDER BY name COLLATE NOCASE")]

    def account(self, user_id: str, names: list[str]) -> dict:
        """Konto nachschlagen; ein unbekanntes wird gemerkt und, wenn der Name zu einem Profil passt, verbunden."""
        with self.conn() as c:
            row = c.execute("SELECT * FROM accounts WHERE user_id=?", (user_id,)).fetchone()
            label = next((n for n in names if n), "Ohne Namen")
            if not row:
                c.execute("INSERT OR IGNORE INTO accounts (user_id, name, mode, seen_at) VALUES (?,?,'neu',?)",
                          (user_id, label, now()))
            if not row or row["mode"] == "neu":
                p = next((r for n in names if n for r in c.execute(
                    "SELECT id FROM profiles WHERE name=?", (n,))), None)
                if p:
                    c.execute("UPDATE accounts SET profile_id=?, mode='profil', name=? WHERE user_id=?",
                              (p["id"], label, user_id))
                row = c.execute("SELECT * FROM accounts WHERE user_id=?", (user_id,)).fetchone()
            return dict(row)

    def accounts_linked(self) -> bool:
        with self.conn() as c:
            return c.execute("SELECT 1 FROM accounts WHERE mode='profil'").fetchone() is not None

    def set_account(self, user_id: str, value: str) -> bool:
        """value: Profil-ID, 'geteilt' oder 'gesperrt'."""
        with self.conn() as c:
            if value.isdigit():
                if not c.execute("SELECT 1 FROM profiles WHERE id=?", (int(value),)).fetchone():
                    return False
                args = ("profil", int(value), user_id)
            elif value in ("geteilt", "gesperrt"):
                args = (value, None, user_id)
            else:
                return False
            return c.execute("UPDATE accounts SET mode=?, profile_id=? WHERE user_id=?", args).rowcount > 0

    # ---------- Sterne, Gesehen ----------
    def personal(self, movies: list[dict]) -> list[dict]:
        """Ergänzt Filme um die Angaben der aktuellen Sicht."""
        view = self.view()
        with self.conn() as c:
            people = {r["id"]: dict(r) for r in c.execute("SELECT * FROM profiles")}
            only = f" WHERE movie_id={int(movies[0]['id'])}" if len(movies) == 1 else ""
            rows = {(r["movie_id"], r["profile_id"]): dict(r) for r in c.execute("SELECT * FROM profile_movies" + only)}
        order = [i for i in people if i in view] + [i for i in people if i not in view]
        for m in movies:
            m["personen"] = []
            for pid in order:
                r = rows.get((m["id"], pid)) or {}
                m["personen"].append({"id": pid, "name": people[pid]["name"], "color": people[pid]["color"],
                                      "aktiv": pid in view, "stars": r.get("stars"), "watched": bool(r.get("watched")),
                                      "watched_at": r.get("watched_at"), "not_for_me": bool(r.get("not_for_me")),
                                      "count": max(r.get("watch_count") or 0, int(bool(r.get("watched"))))})
            mine = [p for p in m["personen"] if p["aktiv"]]
            m["watched"] = int(all(p["watched"] for p in mine))
            m["watch_count"] = max((p["count"] for p in mine), default=0)
            m["not_for_me"] = any(p["not_for_me"] for p in mine)
            m["watched_at"] = max((p["watched_at"] for p in mine if p["watched_at"]), default=None) if m["watched"] else None
        return movies

    def _upsert(self, c, profile_id: int, movie_id: int, **values) -> None:
        if not c.execute("SELECT 1 FROM movies WHERE id=?", (movie_id,)).fetchone():
            return
        c.execute("INSERT OR IGNORE INTO profile_movies (profile_id, movie_id, updated_at) VALUES (?,?,?)",
                  (profile_id, movie_id, now()))
        c.execute(f"UPDATE profile_movies SET {', '.join(k + '=?' for k in values)}, updated_at=? "
                  "WHERE profile_id=? AND movie_id=?", (*values.values(), now(), profile_id, movie_id))

    def set_stars(self, profile_id: int, movie_id: int, stars: int | None) -> None:
        """Sterne setzen heißt auch: gesehen (ohne Datum, der Abend kann Jahre her sein)."""
        with self.conn() as c:
            if stars is None:
                self._upsert(c, profile_id, movie_id, stars=None)
            else:
                self._upsert(c, profile_id, movie_id, stars=max(1, min(10, int(stars))), watched=1, skipped=None)

    def set_skipped(self, profile_id: int, movie_id: int, reason: str | None) -> None:
        with self.conn() as c:
            if reason == "ungesehen":
                self._upsert(c, profile_id, movie_id, skipped=reason, watched=0, watched_at=None)
            else:
                self._upsert(c, profile_id, movie_id, skipped=reason if reason in SKIPS else None)

    def set_not_for_me(self, profile_id: int, movie_id: int, value: bool) -> None:
        with self.conn() as c:
            self._upsert(c, profile_id, movie_id, not_for_me=int(value))

    def toggle_watched(self, movie_id: int) -> None:
        """Schaltet „Gesehen“ für alle Personen der Sicht um."""
        view = self.view()
        with self.conn() as c:
            seen = {r[0] for r in c.execute("SELECT profile_id FROM profile_movies WHERE movie_id=? AND watched=1",
                                            (movie_id,))}
            on = not set(view) <= seen
            for pid in view:
                if on:
                    self._upsert(c, pid, movie_id, watched=1, skipped=None)
                else:
                    self._upsert(c, pid, movie_id, watched=0, watched_at=None, watch_count=0)

    def watched_today(self, movie_id: int) -> None:
        """Zählt eine Sichtung, höchstens eine innerhalb von 12 Stunden (Automatik + Knopf = einmal)."""
        self.count_view(movie_id, 1, dedupe=True)

    def count_view(self, movie_id: int, step: int = 1, profiles: tuple[int, ...] | None = None,
                   dedupe: bool = False) -> None:
        limit = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat(timespec="seconds")
        with self.conn() as c:
            for pid in profiles or self.view():
                r = c.execute("SELECT watched, watched_at, watch_count FROM profile_movies WHERE profile_id=? "
                              "AND movie_id=?", (pid, movie_id)).fetchone()
                seen = max(r["watch_count"], r["watched"]) if r else 0       # altes „Gesehen“ zählt einmal
                if step > 0:
                    if dedupe and r and seen and (r["watched_at"] or "") > limit:
                        continue
                    self._upsert(c, pid, movie_id, watched=1, watched_at=now(), watch_count=seen + 1, skipped=None)
                elif seen > 1:
                    self._upsert(c, pid, movie_id, watched=1, watch_count=seen - 1)
                elif seen:
                    self._upsert(c, pid, movie_id, watched=0, watched_at=None, watch_count=0)

    def next_to_rate(self, profile_id: int) -> tuple[int | None, dict]:
        """Nächster Titel der Schnellbewertung: erst Gesehenes und eigene Kategorien, dann bekannte Titel."""
        owned = "m.id IN (SELECT movie_id FROM editions WHERE kind!='leihe')"
        joined = f"FROM movies m LEFT JOIN profile_movies p ON p.movie_id=m.id AND p.profile_id=? WHERE {owned}"
        open_ = " AND p.stars IS NULL AND p.skipped IS NULL AND COALESCE(p.not_for_me,0)=0"
        with self.conn() as c:
            row = c.execute(
                f"""SELECT m.id {joined}{open_} ORDER BY (COALESCE(p.watched,0)=1 OR m.id IN (SELECT mt.movie_id
                    FROM movie_tags mt JOIN tags t ON t.id=mt.tag_id WHERE t.profile_id=?)) DESC,
                    COALESCE(m.rating,0) + (ABS(RANDOM()) % 30) / 10.0 DESC LIMIT 1""", (profile_id, profile_id)).fetchone()
            counts = {"offen": c.execute(f"SELECT COUNT(*) {joined}{open_}", (profile_id,)).fetchone()[0],
                      "bewertet": c.execute(f"SELECT COUNT(*) {joined} AND p.stars IS NOT NULL", (profile_id,)).fetchone()[0]}
            return (row[0] if row else None), counts

    def merge_personal(self, c, source: int, target: int) -> None:
        """Beim Zusammenführen zweier Einträge: vorhandene Angaben am Ziel gehen vor."""
        for r in c.execute("SELECT * FROM profile_movies WHERE movie_id=?", (source,)).fetchall():
            self._merge(c, {**dict(r), "movie_id": target})

    def _merge(self, c, r: dict) -> None:
        stars = r.get("stars") if isinstance(r.get("stars"), int) and 1 <= r["stars"] <= 10 else None
        c.execute(
            """INSERT INTO profile_movies (profile_id, movie_id, stars, watched, watched_at, not_for_me, skipped, updated_at,
               watch_count) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (profile_id, movie_id) DO UPDATE SET
               stars=COALESCE(stars, excluded.stars), watched=MAX(watched, excluded.watched),
               watched_at=COALESCE(watched_at, excluded.watched_at), not_for_me=MAX(not_for_me, excluded.not_for_me),
               skipped=COALESCE(skipped, excluded.skipped), watch_count=MAX(watch_count, excluded.watch_count)""",
            (r["profile_id"], r["movie_id"], stars, int(bool(r.get("watched"))), r.get("watched_at"),
             int(bool(r.get("not_for_me"))), r.get("skipped") if r.get("skipped") in SKIPS else None,
             r.get("updated_at") or now(), r.get("watch_count") if isinstance(r.get("watch_count"), int) else 0))
