"""TMDB-Anbindung (Read Access Token, API v3)."""
import re

import httpx

API = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p"


def poster_url(path: str | None, size: str = "w342") -> str | None:
    return f"{IMG}/{size}{path}" if path else None


EDITION_WORDS = (r"Limited|Collector'?s|Special|Deluxe|Ultimate|Anniversary|Extended|Uncut|Ungeschnitten|Mediabook|"
                 r"Steel\s*book|Edition|Remastered|Director'?s\s*Cut|Kinofassung|Digibook|Digipak|Exklusiv|exclusive")


def clean_title(title: str) -> str:
    """Entfernt Store- und Ausgabe-Zusätze: '[Blu-ray]', '(4K UHD)', '(2026)', 'Limited Steelbook Edition', '- The Movie -'."""
    t = re.sub(r"\[[^\]]*\]", "", title)
    t = re.sub(r"\((?:[^)]*(?:\d{4}|4K|UHD|Blu-?ray|DVD|OmU|OV|dt\.|Edition|Steelbook|Mediabook|Cut|Fassung|Version|"
               r"Extended|Uncut|Unrated|Remaster|Kinofassung|Langfassung)[^)]*)\)", "", t, flags=re.I)
    t = re.sub(rf"\b(?:{EDITION_WORDS})\b\.?", "", t, flags=re.I)
    t = re.sub(r"\(\s*(?:Cut|Fassung|Version)?\s*\)", "", t, flags=re.I)        # Reste wie "( Cut)"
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


def year_in_title(title: str) -> int | None:
    m = re.search(r"\((\d{4})\)", title)
    return int(m.group(1)) if m else None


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

    async def search(self, query: str, year: int | None = None) -> list[dict]:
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
            }
            for r in data.get("results", [])[:12]
        ]

    async def details(self, tmdb_id: int) -> dict:
        d = await self._get(f"/movie/{tmdb_id}", append_to_response="credits,videos",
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
            "rating": d.get("vote_average"),
            "trailer_key": trailers[0]["key"] if trailers else None,
        }
