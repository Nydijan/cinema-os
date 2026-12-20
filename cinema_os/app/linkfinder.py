"""Abspiel-Links ohne Beleg finden: Apple-Katalog (tv.apple.com), JustWatch, iTunes-Suche.

Keine dieser Schnittstellen ist offiziell. Jeder Fund wird an der Version gespeichert,
damit ein Film auch dann startbar bleibt, wenn sich eine Quelle später ändert.
"""
from __future__ import annotations

import logging
import re
import unicodedata

import httpx

log = logging.getLogger("cinema_os.links")
ASIN = re.compile(r"(?:/detail/|/dp/|asin=)(B0[0-9A-Z]{8})")
UMC_URL = re.compile(r"https://tv\.apple\.com/[a-z]{2}/(?:movie|show|season)/[^\s\"?#]*?/?umc\.cmc\.[a-z0-9]+")

UTS = "https://uts-api.itunes.apple.com/uts/v3/search/incremental"
UTS_PARAMS = {"caller": "web", "locale": "de-DE", "pfm": "web", "sf": "143443", "v": "82",
              "utscf": "OjAAAAAAAAA~", "utsk": "6e3013c6d6fae3c2::::::235656c069bb0efb"}
JUSTWATCH = "https://apis.justwatch.com/graphql"
JW_QUERY = """query GetSearchTitles($country: Country!, $language: Language!, $q: String!, $first: Int!,
                               $types: [ObjectType!]) {
  popularTitles(country: $country, first: $first, filter: {searchQuery: $q, objectTypes: $types}) {
    edges { node { objectType
      content(country: $country, language: $language) { title originalReleaseYear externalIds { tmdbId } }
      offers(country: $country, platform: WEB) { monetizationType standardWebURL package { technicalName clearName } }
    } }
  }
}"""
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                         "Version/17.0 Safari/605.1.15", "Accept": "application/json"}


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _same(a: str, b: str) -> bool:
    a, b = norm(a), norm(b)
    return bool(a) and (a == b or a.startswith(b + " ") or b.startswith(a + " "))


async def justwatch(client: httpx.AsyncClient, title: str, year: int | None, tmdb_id: int | None,
                    media: str = "movie") -> dict:
    """{'apple': tv.apple.com-Link, 'amazon': ASIN} – Treffer bevorzugt über die TMDB-ID."""
    r = await client.post(JUSTWATCH, json={"query": JW_QUERY, "variables": {
        "country": "DE", "language": "de", "q": title, "first": 8,
        "types": ["SHOW"] if media == "tv" else ["MOVIE"]}}, headers=HEADERS)
    r.raise_for_status()
    edges = (((r.json().get("data") or {}).get("popularTitles") or {}).get("edges")) or []
    best = None
    for e in edges:
        node = e.get("node") or {}
        c = node.get("content") or {}
        tid = ((c.get("externalIds") or {}).get("tmdbId"))
        if tmdb_id and tid and str(tid) == str(tmdb_id):
            best = node
            break
        if not best and _same(c.get("title", ""), title) and (not year or not c.get("originalReleaseYear")
                                                           or abs(int(c["originalReleaseYear"]) - year) <= 1):
            best = node
    out = {}
    for o in (best or {}).get("offers") or []:
        pkg = ((o.get("package") or {}).get("technicalName") or "").lower()
        url = o.get("standardWebURL") or ""
        if pkg == "itunes" and "apple" not in out:
            m = UMC_URL.search(url)
            if m:
                out["apple"] = m.group(0)
        if pkg in ("amazon", "amazonprime", "amazonvideo") and "amazon" not in out:
            m = ASIN.search(url)
            if m:
                out["amazon"] = m.group(1)
    return out


def _walk(obj):
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


async def apple_catalog(client: httpx.AsyncClient, title: str, year: int | None) -> str | None:
    """Katalogsuche von tv.apple.com."""
    r = await client.get(UTS, params={**UTS_PARAMS, "q": title}, headers=HEADERS)
    r.raise_for_status()
    hits = []
    for d in _walk(r.json()):
        if str(d.get("id", "")).startswith("umc.cmc.") and str(d.get("type", "")).lower() == "movie" and d.get("title"):
            url = d.get("url") or ""
            if "tv.apple.com" not in url:
                url = f"https://tv.apple.com/de/movie/{d['id']}"
            y = None
            if isinstance(d.get("releaseDate"), (int, float)):
                import datetime
                y = datetime.datetime.fromtimestamp(d["releaseDate"] / 1000, tz=datetime.timezone.utc).year
            hits.append((d["title"], y, url))
    for t, y, url in hits:
        if _same(t, title) and (not year or not y or abs(y - year) <= 1):
            return url
    return None


async def itunes(client: httpx.AsyncClient, title: str, year: int | None) -> str | None:
    """Alte iTunes-Suche → Store-ID → Weiterleitung auf tv.apple.com."""
    r = await client.get("https://itunes.apple.com/search",
                         params={"term": title, "entity": "movie", "country": "DE", "limit": 10})
    results = r.json().get("results", [])
    results = [x for x in results if _same(x.get("trackName", ""), title)] or results[:1]
    if year:
        results.sort(key=lambda x: abs(int((x.get("releaseDate") or "0")[:4] or 0) - year))
    for x in results[:2]:
        link = await apple_from_store_id(client, str(x.get("trackId") or ""))
        if link:
            return link
    return None


async def apple_from_store_id(client: httpx.AsyncClient, store_id: str, media: str = "movie") -> str | None:
    if not store_id or not store_id.isdigit():
        return None
    kinds = ("tv-season", "movie") if media == "tv" else ("movie",)
    for kind in kinds:
        r = await client.get(f"https://itunes.apple.com/de/{kind}/id{store_id}", follow_redirects=False)
        loc = r.headers.get("location", "")
        if "tv.apple.com" in loc and "umc." in loc:
            return loc
    return None


async def find(source: str, titles: list[str], year: int | None, tmdb_id: int | None,
               client: httpx.AsyncClient, report: list | None = None, media: str = "movie") -> str | None:
    """Sucht einen Link für 'apple' (tv.apple.com) oder 'amazon' (ASIN). report sammelt Ergebnisse je Quelle."""
    titles = [t for t in dict.fromkeys(titles) if t]

    def note(name, result, error=None):
        if report is not None:
            report.append({"source": name, "result": result, "error": error})
        log.info("Link-Suche %s: %s", name, result or error or "nichts gefunden")

    # 1. JustWatch (Treffer über die TMDB-ID, liefert Apple und Amazon)
    for t in titles[:2]:
        try:
            jw = await justwatch(client, t, year, tmdb_id, media)
            note(f"JustWatch „{t}“", jw.get(source))
            if jw.get(source):
                return jw[source]
        except (httpx.HTTPError, ValueError) as e:
            note(f"JustWatch „{t}“", None, f"{type(e).__name__}: {e}"[:160])
            break
    if source != "apple" or media == "tv":
        return None
    # 2. Apple-Katalog
    for t in titles[:2]:
        try:
            link = await apple_catalog(client, t, year)
            note(f"Apple-Katalog „{t}“", link)
            if link:
                return link
        except (httpx.HTTPError, ValueError) as e:
            note(f"Apple-Katalog „{t}“", None, f"{type(e).__name__}: {e}"[:160])
            break
    # 3. iTunes-Suche
    for t in titles[:2]:
        try:
            link = await itunes(client, t, year)
            note(f"iTunes-Suche „{t}“", link)
            if link:
                return link
        except (httpx.HTTPError, ValueError) as e:
            note(f"iTunes-Suche „{t}“", None, f"{type(e).__name__}: {e}"[:160])
    return None
