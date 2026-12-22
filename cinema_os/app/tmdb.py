"""TMDB-Anbindung (Read Access Token, API v3)."""
import re

import httpx

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p"


IMG_PATH_RE = re.compile(r"/[A-Za-z0-9_-]{1,64}\.(?:jpg|jpeg|png|webp|svg)")
TITLE_MAX = 300           # Store-Titel länger als das sind kein echter Film, sondern Müll oder ein Angriff


def safe_img_path(path: str | None) -> str | None:
    """Nur echte TMDB-Bildpfade ('/abc123.jpg') durchlassen – sie landen in style="url('…')"."""
    return path if isinstance(path, str) and IMG_PATH_RE.fullmatch(path) else None


def poster_url(path: str | None, size: str = "w342") -> str | None:
    path = safe_img_path(path)
    return f"{IMG}/{size}{path}" if path else None


EDITION_WORDS = (r"Limited|Collector'?s|Special|Deluxe|Ultimate|Anniversary|Extended|Uncut|Ungeschnitten|Mediabook|"
                 r"Steel\s*book|Edition|Remastered|Director'?s\s*Cut|Kinofassung|Digibook|Digipak|Exklusiv|exclusive")


PAREN_EXTRA = re.compile(r"\d{4}|4K|UHD|Blu-?ray|DVD|OmU|OV|dt\.|Edition|Steelbook|Mediabook|Cut|Fassung|Version|"
                         r"Extended|Uncut|Unrated|Remaster|Kinofassung|Langfassung", re.I)


def clean_title(title: str) -> str:
    """Entfernt Store- und Ausgabe-Zusätze: '[Blu-ray]', '(4K UHD)', '(2026)', 'Limited Steelbook Edition', '- The Movie -'."""
    # Länge begrenzen und nur Klammern ohne innere Klammern prüfen: verschachtelte, unbeschränkte
    # Quantoren liefen bei langen Titeln ohne schließende Klammer kubisch (Event-Loop blockiert).
    t = re.sub(r"\[[^\[\]]{0,200}\]", "", (title or "")[:TITLE_MAX])
    t = re.sub(r"\(([^()]{0,200})\)", lambda m: "" if PAREN_EXTRA.search(m.group(1)) else m.group(0), t)
    t = re.sub(rf"\b(?:{EDITION_WORDS})\b\.?", "", t, flags=re.I)
    t = re.sub(r"\([ \t]{0,20}(?:Cut|Fassung|Version)?[ \t]{0,20}\)", "", t, flags=re.I)  # Reste wie "( Cut)"
    t = re.sub(r"\s*[-–:]\s*(?:The Movie|Der Film|Film)\s*[-–]?\s*$", "", t.strip(), flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -–:,")


CUT_RE = re.compile(r"(Extended|Director'?s|Ultimate|Final|Theatrical|Unrated|Uncut|Kinofassung|Langfassung|"
                    r"Extended\s+Director'?s)\s*(?:[\w']+\s+)?(Cut|Edition|Fassung|Version)?\b", re.I)


def cut_in_title(title: str) -> str | None:
    """Fassung aus dem Store-Titel, z. B. 'Extended Cut' aus 'Rock Of Ages (Extended Cut)'."""
    m = CUT_RE.search(title or "")
    if not m:
        return None
    word = m.group(1)
    if word.lower() in ("kinofassung", "langfassung", "uncut", "unrated"):
        return word[0].upper() + word[1:]
    return f"{word} {m.group(2) or 'Cut'}".replace("Directors", "Director's")


def norm_title(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


SEASON_RE = re.compile(r"(?:Staffel|Season|Series)\s*(\d{1,2})(?:\s*[-–&+]\s*(\d{1,2}))?|(\d{1,2})\.\s*Staffel|\bS(\d{1,2})\b",
                       re.I)


TV_WORDS = re.compile(r"Staffel|Season|Series\b|Serie\b|Komplettbox|Gesamtbox|komplette|complete|Mini-?serie|"
                      r"Mehrteiler|Folge|Episode|Volume|Vol\.", re.I)


def tv_queries(title: str) -> list[str]:
    """Suchbegriffe für Serien: Teile mit Staffel-/Box-Wörtern abschneiden, notfalls nur der Haupttitel."""
    t = clean_title(title)
    parts = [p.strip() for p in re.split(r"\s+[-–]\s+|:\s+|\s*\|\s*", t) if p.strip()]
    keep = []
    for p in parts:
        if TV_WORDS.search(p):
            break
        keep.append(p)
    full = ": ".join(keep) if keep else re.sub(r"\b(?:Staffel|Season)\b.*$", "", t, flags=re.I).strip(" -–:,")
    out = [q for q in dict.fromkeys([full, keep[0] if keep else "", t]) if q]
    return out


def season_in_title(title: str) -> str | None:
    """'Staffel 2' → '2', 'Staffel 1-3' → '1–3', 'Die komplette Serie' → 'komplett'."""
    m = SEASON_RE.search(title or "")
    if m:
        a = m.group(1) or m.group(3) or m.group(4)
        return f"{int(a)}–{int(m.group(2))}" if m.group(2) else str(int(a))
    if re.search(r"komplette Serie|Complete Series|Gesamtbox|Komplettbox|alle Staffeln", title or "", re.I):
        return "komplett"
    return None


def year_in_title(title: str) -> int | None:
    m = re.search(r"\((\d{4})\)", title)
    return int(m.group(1)) if m else None


BOX_RE = re.compile(
    r"\b(?:Box[- ]?Set|Boxset|Film[- ]?Box|Movie[- ]?Collection|Collection|Kollektion|Sammlung|Trilogie|Trilogy|"
    r"Quadrilogie|Saga|Anthology|Anthologie|Double[- ]?Feature|Doppelpack|Teil(?:e)?\s*\d+\s*[-–&+]\s*\d+|"
    r"\d+\s*[-–]\s*\d+|\d+er[- ]?(?:Film|Box|Set|Pack|Collection)\S*|\d+\s*Filme)\b", re.I)


def is_box(title: str) -> bool:
    """Sieht der Store-Titel nach einer Box mit mehreren Filmen aus?"""
    return bool(BOX_RE.search(title or ""))


def box_query(title: str) -> str:
    """Suchbegriff für die Filmreihe: 'Drachenzähmen leicht gemacht - Das 3er Film-Boxset' → 'Drachenzähmen leicht gemacht'."""
    t = BOX_RE.sub(" ", clean_title(title))
    tail = re.compile(r"(?:\s|[-–:,&]|\b(?:die|das|der|the|komplette|complete|gesamte|ultimate|spielfilm|film|filme|"
                      r"\d+(?:th|st|nd|rd|\.)?|teil|teile)\b)+$", re.I)
    t = tail.sub("", t.strip())
    return re.sub(r"\s+", " ", t).strip(" -–:,") or clean_title(title)


def _today() -> str:
    from datetime import date
    return date.today().isoformat()


class TMDBError(Exception):
    pass


class TMDB:
    def __init__(self, token: str, language: str = "de-DE", region: str = "DE",
                 transport: httpx.AsyncBaseTransport | None = None):
        self.language, self.region = language, region
        self.client = httpx.AsyncClient(
            base_url=API, timeout=10, transport=transport,
            headers={"Authorization": f"Bearer {token}", "accept": "application/json"},
        )

    async def _get(self, path: str, **params) -> dict:
        try:
            r = await self.client.get(path, params={"language": self.language, **params})
        except httpx.HTTPError as e:
            raise TMDBError(f"TMDB nicht erreichbar: {e}") from e
        if r.status_code == 401:
            raise TMDBError("TMDB-Token ungültig. Bitte in den App-Einstellungen prüfen.")
        if r.status_code >= 400:
            raise TMDBError(f"TMDB-Fehler {r.status_code}")
        return r.json()

    async def search(self, query: str, year: int | None = None, tv: bool = False) -> list[dict]:
        """Filme suchen; mit tv=True zusätzlich Serien (Ergebnisse tragen 'media')."""
        if tv:
            movies = await self.search(query, year)
            try:
                shows = await self.search_tv(query)
            except TMDBError:
                shows = []
            q = norm_title(clean_title(query))
            exact = [r for r in shows if norm_title(r["title"]) == q or norm_title(r.get("original_title") or "") == q]
            rest = [r for r in shows if r not in exact]
            return (exact + movies + rest)[:14]
        params = {"query": clean_title(query), "region": self.region, "include_adult": "false"}
        if year := year or year_in_title(query):
            params["year"] = year
        data = await self._get("/search/movie", **params)
        if not data.get("results") and "year" in params:      # Jahr im Store weicht manchmal ab
            params.pop("year")
            data = await self._get("/search/movie", **params)
        return [
            {
                "tmdb_id": r["id"],
                "title": r.get("title") or r.get("original_title"),
                "original_title": r.get("original_title"),
                "year": int(r["release_date"][:4]) if r.get("release_date") else None,
                "overview": r.get("overview"),
                "poster": poster_url(r.get("poster_path"), "w185"),
                "rating": r.get("vote_average"),
                "media": "movie",
            }
            for r in data.get("results", [])[:12]
        ]

    async def search_tv(self, query: str) -> list[dict]:
        data = {}
        for q in tv_queries(query):
            data = await self._get("/search/tv", query=q, include_adult="false")
            if data.get("results"):
                break
        return [{"tmdb_id": r["id"], "title": r.get("name") or r.get("original_name"),
                 "original_title": r.get("original_name"),
                 "year": int(r["first_air_date"][:4]) if r.get("first_air_date") else None,
                 "overview": r.get("overview"), "poster": poster_url(r.get("poster_path"), "w185"),
                 "rating": r.get("vote_average"), "media": "tv"} for r in data.get("results", [])[:8]]

    async def search_collections(self, query: str) -> list[dict]:
        data = await self._get("/search/collection", query=query, include_adult="false")
        return [{"id": r["id"], "name": r.get("name") or r.get("original_name"),
                 "poster": poster_url(r.get("poster_path"), "w185")} for r in data.get("results", [])[:6]]

    async def collection(self, collection_id: int) -> dict:
        d = await self._get(f"/collection/{collection_id}")
        parts = [{"tmdb_id": p["id"], "title": p.get("title") or p.get("original_title"),
                  "year": int(p["release_date"][:4]) if p.get("release_date") else None,
                  "poster": poster_url(p.get("poster_path"), "w185"),
                  "released": bool(p.get("release_date")) and p["release_date"] <= _today(),
                  "date": p.get("release_date") or None}
                 for p in d.get("parts", [])]
        parts.sort(key=lambda p: (p["year"] or 9999))
        by_id = {r["id"]: r for r in d.get("parts", [])}
        for p in parts:
            p["poster_path"] = by_id.get(p["tmdb_id"], {}).get("poster_path")
        return {"id": d.get("id"), "name": d.get("name"), "parts": parts, "overview": d.get("overview"),
                "poster_path": d.get("poster_path"), "backdrop_path": d.get("backdrop_path")}

    async def keywords(self, tmdb_id: int, media: str = "movie") -> list[str]:
        return _keywords(await self._get(f"/{'tv' if media == 'tv' else 'movie'}/{tmdb_id}/keywords")) or []

    async def collection_of(self, tmdb_id: int) -> tuple[int | None, str | None]:
        """Zu welcher TMDB-Reihe gehört ein Film? (für ältere Einträge ohne gespeicherte ID)"""
        d = await self._get(f"/movie/{tmdb_id}")
        c = d.get("belongs_to_collection") or {}
        return c.get("id"), c.get("name")

    async def details(self, tmdb_id: int, media: str = "movie") -> dict:
        if media == "tv":
            return await self.details_tv(tmdb_id)
        d = await self._get(f"/movie/{tmdb_id}", append_to_response="credits,videos,keywords",
                            include_video_language="de,en")
        crew = d.get("credits", {}).get("crew", [])
        directors = [p["name"] for p in crew if p.get("job") == "Director"]
        trailers = [v for v in d.get("videos", {}).get("results", [])
                    if v.get("site") == "YouTube" and v.get("type") == "Trailer"]
        trailers.sort(key=lambda v: (v.get("iso_639_1") != self.language[:2], not v.get("official")))
        return {
            "tmdb_id": d["id"],
            "title": d.get("title") or d.get("original_title"),
            "original_title": d.get("original_title"),
            "year": int(d["release_date"][:4]) if d.get("release_date") else None,
            "runtime": d.get("runtime") or None,
            "overview": d.get("overview"),
            "genres": [g["name"] for g in d.get("genres", [])],
            "director": ", ".join(directors) or None,
            "cast": [p["name"] for p in d.get("credits", {}).get("cast", [])[:8]],
            "poster_path": d.get("poster_path"),
            "backdrop_path": d.get("backdrop_path"),
            "collection_name": (d.get("belongs_to_collection") or {}).get("name"),
            "collection_id": (d.get("belongs_to_collection") or {}).get("id"),
            "rating": d.get("vote_average"),
            "trailer_key": trailers[0]["key"] if trailers else None,
            "imdb_id": d.get("imdb_id") or None,
            "keywords": _keywords(d.get("keywords")),
            "media": "movie",
        }

    async def details_tv(self, tmdb_id: int) -> dict:
        d = await self._get(f"/tv/{tmdb_id}", append_to_response="credits,videos,external_ids",
                            include_video_language="de,en")
        trailers = [v for v in d.get("videos", {}).get("results", [])
                    if v.get("site") == "YouTube" and v.get("type") in ("Trailer", "Teaser")]
        trailers.sort(key=lambda v: (v.get("type") != "Trailer", v.get("iso_639_1") != self.language[:2],
                                     not v.get("official")))
        runtimes = d.get("episode_run_time") or []
        return {
            "tmdb_id": d["id"], "media": "tv",
            "title": d.get("name") or d.get("original_name"),
            "original_title": d.get("original_name"),
            "year": int(d["first_air_date"][:4]) if d.get("first_air_date") else None,
            "runtime": (sum(runtimes) // len(runtimes)) if runtimes else None,
            "overview": d.get("overview"),
            "genres": [g["name"] for g in d.get("genres", [])],
            "director": ", ".join(p["name"] for p in d.get("created_by", [])) or None,
            "cast": [p["name"] for p in d.get("credits", {}).get("cast", [])[:8]],
            "poster_path": d.get("poster_path"), "backdrop_path": d.get("backdrop_path"),
            "collection_name": None, "rating": d.get("vote_average"),
            "trailer_key": trailers[0]["key"] if trailers else None,
            "imdb_id": (d.get("external_ids") or {}).get("imdb_id") or None,
            "seasons": d.get("number_of_seasons"),
            "episodes": d.get("number_of_episodes"),
        }

    async def imdb_id(self, tmdb_id: int, media: str = "movie") -> str | None:
        d = await self._get(f"/{'tv' if media == 'tv' else 'movie'}/{tmdb_id}/external_ids")
        return d.get("imdb_id") or None


def _keywords(data: dict | None) -> list[str] | None:
    """TMDB liefert Schlagwörter bei Filmen unter „keywords“, bei Serien unter „results“ (immer englisch)."""
    if not isinstance(data, dict):
        return None
    return sorted({k["name"].strip().lower() for k in data.get("keywords") or data.get("results") or [] if k.get("name")})
