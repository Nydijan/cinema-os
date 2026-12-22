"""„Was schauen wir heute?“ – Vorschläge aus der eigenen Sammlung, komplett lokal gerechnet.

Jeder Titel ist ein Bündel aus Merkmalen (Genre, Regie, Besetzung, TMDB-Schlagwörter, Reihe); seltene zählen mehr.
Aus den Sternen einer Person wird geschätzt, wie ihr ein Titel gefällt: Ähnlichkeit zu Hoch- und Niedrigbewertetem,
ausgehend von ihrem Durchschnitt und der TMDB-Wertung. Zu zweit zählt vor allem die niedrigere Schätzung."""
from __future__ import annotations

import math
import random
import re
from datetime import datetime, timedelta, timezone

from . import player

DISCS = ("uhd", "bluray", "dvd")
FEW = 10                      # darunter gilt die Grundlage als dünn
PAUSE_DAYS = 90               # so lange kommt ein gerade gesehener Film nicht wieder
FAVORITE = re.compile(r"favou?rit|liebling|best", re.I)

# Name → (eins dieser Genres, eins dieser Schlagwörter, keins dieser Genres)
MOODS: dict[str, tuple[str, set, set, set]] = {
    "lustig": ("Lustig", {"Komödie"}, set(), {"Horror", "Kriegsfilm"}),
    "wohl": ("Wohlfühlen", {"Komödie", "Familie", "Musik", "Liebesfilm", "Animation"}, set(),
             {"Horror", "Thriller", "Kriegsfilm", "Krimi", "Action"}),
    "spannend": ("Spannend", {"Thriller", "Krimi", "Mystery"}, set(), set()),
    "action": ("Action", {"Action", "Action & Adventure"}, set(), set()),
    "welten": ("Andere Welten", {"Science Fiction", "Fantasy", "Sci-Fi & Fantasy"}, set(), set()),
    "kopf": ("Zum Nachdenken", set(), {
        "philosophy", "philosophical", "existentialism", "existential", "time travel", "time loop", "time paradox",
        "time-manipulation", "memory", "false memory", "implanted memory", "memory transfer", "dreams", "dream world",
        "subconscious", "consciousness", "simulated reality", "alternate reality", "alternative reality",
        "reality-bending", "reality vs fantasy", "loss of sense of reality", "parallel universe", "nonlinear timeline",
        "artificial intelligence (a.i.)", "identity crisis", "free will", "moral dilemma", "moral conflict", "morality",
        "meaning of life", "human nature", "mind-blowing", "mind game", "first contact"}, {"Familie"}),
    "romantisch": ("Romantisch", {"Liebesfilm"}, set(), {"Horror"}),
    "gruselig": ("Gruselig", {"Horror"}, set(), set()),
    "heist": ("Heist", set(), {
        "heist", "money heist", "diamond heist", "jewel heist", "art heist", "bank heist", "heist gone wrong", "robbery",
        "bank robbery", "armed robbery", "armored car robbery", "train robbery", "hold-up robbery", "casino robbery",
        "robbery crew", "robbery gang", "gang of thieves", "bank robber", "master thief", "professional thief",
        "jewel thief", "art thief", "con artist", "con man", "caper"}, set()),
}
FILTERS = {"zeit": "Laufzeit", "stimmung": "Stimmung", "stand": "Gesehen", "k4": "4K", "quelle": "Quelle"}


def clean(q: dict, tags: list[dict]) -> dict:
    """Nur bekannte Werte aus der Adresse übernehmen."""
    mood = str(q.get("stimmung") or "")
    if mood.startswith("kat:") and mood[4:] in {str(t["id"]) for t in tags}:
        pass
    elif mood not in MOODS:
        mood = ""
    return {"art": "tv" if q.get("art") == "tv" else "movie", "stimmung": mood,
            "zeit": int(q["zeit"]) if str(q.get("zeit")) in ("90", "105", "120", "150") else 0,
            "stand": q.get("stand") if q.get("stand") in ("neu", "wieder") else "",
            "k4": bool(q.get("k4")), "quelle": q.get("quelle") if q.get("quelle") in ("stream", "disc") else ""}


def editions_for(m: dict, f: dict) -> list[dict]:
    """Ausgaben, die alle Formatwünsche gleichzeitig erfüllen (4K-Disc plus HD-Stream ist kein 4K-Stream)."""
    return [e for e in m["editions"] if e["kind"] == "kauf" and (not f["k4"] or e.get("video") == "4K")
            and (not f["quelle"] or (e["source"] in DISCS) == (f["quelle"] == "disc")) and player.playable(e)]


def mood_fits(m: dict, mood: str) -> bool:
    if not mood:
        return True
    if mood.startswith("kat:"):
        return int(mood[4:]) in m["tag_ids"]
    _, genres, words, never = MOODS[mood]
    have = set(m.get("genres") or [])
    return not have & never and bool(have & genres or set(m.get("keywords") or []) & words)


def fits(m: dict, f: dict, today: datetime) -> bool:
    if m["media"] != f["art"] or m["not_for_me"]:
        return False
    if f["zeit"] and not (m.get("runtime") and m["runtime"] <= f["zeit"]):      # unbekannte Laufzeit zählt nicht als passend
        return False
    mine = [p for p in m["personen"] if p["aktiv"]]
    if f["stand"] == "neu" and any(p["watched"] for p in mine):
        return False
    if f["stand"] == "wieder" and not all(p["watched"] for p in mine):
        return False
    recent = (today - timedelta(days=PAUSE_DAYS)).isoformat()
    if any(p["watched_at"] and p["watched_at"] > recent for p in mine):
        return False
    return mood_fits(m, f["stimmung"]) and bool(editions_for(m, f))


class Taste:
    """Merkmale der ganzen Sammlung; schätzt pro Person."""
    WEIGHT = {"g": .6, "r": 1.6, "b": 1.0, "k": 1.0, "c": 2.0}

    def __init__(self, movies: list[dict]):
        feats = {m["id"]: self._features(m) for m in movies}
        df: dict[tuple, int] = {}
        for fs in feats.values():
            for x in fs:
                df[x] = df.get(x, 0) + 1
        n = max(len(movies), 2)
        self.vec: dict[int, dict] = {}
        for mid, fs in feats.items():
            v = {x: self.WEIGHT[x[0]] * math.log(1 + n / df[x]) for x in fs if df[x] > 1}
            norm = math.sqrt(sum(w * w for w in v.values())) or 1
            self.vec[mid] = {x: w / norm for x, w in v.items()}
        self.movies = {m["id"]: m for m in movies}

    @staticmethod
    def _features(m: dict) -> set[tuple]:
        out = {("g", g) for g in m.get("genres") or []}
        out |= {("r", d.strip()) for d in (m.get("director") or "").split(",") if d.strip()}
        out |= {("b", c) for c in (m.get("cast") or [])[:5]}
        out |= {("k", k) for k in m.get("keywords") or []}
        if m.get("collection_id"):
            out.add(("c", m["collection_id"]))
        return out

    def sim(self, a: int, b: int) -> float:
        x, y = self.vec[a], self.vec[b]
        if len(x) > len(y):
            x, y = y, x
        return sum(w * y[k] for k, w in x.items() if k in y)

    def signals(self, pid: int, tags: list[dict]) -> tuple[float, dict[int, float], int]:
        """Durchschnitt (halbe Sterne), Ausschlag je Titel (−1 … 1), Zahl der Bewertungen."""
        own = {t["id"]: 1.0 if FAVORITE.search(t["name"]) else .4 for t in tags if t["profile_id"] == pid}
        stars, values = {}, {}
        for m in self.movies.values():
            p = next(p for p in m["personen"] if p["id"] == pid)
            if p["stars"]:
                stars[m["id"]] = p["stars"]
            elif p["not_for_me"]:
                values[m["id"]] = -.8
            else:
                liked = max((own[t] for t in m["tag_ids"] if t in own), default=0)
                if liked:
                    values[m["id"]] = liked
        mean = (sum(stars.values()) + 5 * 7) / (len(stars) + 5)
        for mid, s in stars.items():
            values[mid] = max(-1.0, min(1.0, (s - mean) / 3))
        return mean, values, len(stars)

    def estimate(self, pid: int, tags: list[dict], ids: list[int]) -> dict[int, dict]:
        mean, values, count = self.signals(pid, tags)
        post: dict[tuple, list] = {}
        for mid in values:
            for x, w in self.vec[mid].items():
                post.setdefault(x, []).append((mid, w))
        out = {}
        for mid in ids:
            sims: dict[int, float] = {}
            for x, w in self.vec[mid].items():
                for other, w2 in post.get(x, ()):
                    if other != mid:
                        sims[other] = sims.get(other, 0) + w * w2
            # Gewichte an echten Bewertungen geprüft (jeden Titel einmal weglassen und schätzen)
            weight = sum(s ** 3 for s in sims.values())
            lean = sum(s ** 3 * values[o] for o, s in sims.items()) / (weight + .3)
            m = self.movies[mid]
            est = mean + 3 * lean + .6 * ((m.get("rating") or 6.5) - 7)
            own = next(p for p in m["personen"] if p["id"] == pid)["stars"]
            if own:
                est = .85 * own + .15 * est
            likes = sorted((o for o, s in sims.items() if values[o] >= .4 and s >= .12), key=lambda o: -sims[o] * values[o])
            out[mid] = {"wert": max(1.0, min(10.0, est)), "eigene": own, "aehnlich": likes[:2], "zahl": count}
        return out


def suggest(movies: list[dict], tags: list[dict], f: dict, skip: set[int] = frozenset(), n: int = 3,
            today: datetime | None = None) -> dict:
    """movies: gekaufte Titel mit editions, tag_ids und personen (siehe Database.pool)."""
    today = today or datetime.now(timezone.utc)
    hits = [m for m in movies if fits(m, f, today)]
    rest = [m for m in hits if m["id"] not in skip]
    people = [p for p in movies[0]["personen"] if p["aktiv"]] if movies else []
    out = {"treffer": len(hits), "rest": len(rest), "filme": [], "lockern": [], "wenig": [], "personen": people}
    if not hits:
        for key in FILTERS:
            if f[key]:
                k = sum(1 for m in movies if fits(m, {**f, key: "" if key != "zeit" else 0}, today))
                if k:
                    out["lockern"].append({"feld": key, "name": FILTERS[key], "zahl": k})
        return out
    taste = Taste(movies)
    by_person = {p["id"]: taste.estimate(p["id"], tags, [m["id"] for m in rest]) for p in people}
    for p in people:
        count = sum(1 for m in movies for q in m["personen"] if q["id"] == p["id"] and q["stars"])
        if count < FEW:
            out["wenig"].append({"name": p["name"], "zahl": count})
    # Etwas Abwechslung von Tag zu Tag, beim Neuladen aber dieselben Vorschläge
    dice = random.Random(f"{today.date()}-{[p['id'] for p in people]}")
    score = {}
    for m in sorted(rest, key=lambda m: m["id"]):
        w = [by_person[p["id"]][m["id"]]["wert"] for p in people]
        score[m["id"]] = .7 * min(w) + .3 * sum(w) / len(w) + dice.random() * .8
    known = lambda m: any(p["aktiv"] and (p["stars"] or p["watched"]) for p in m["personen"])
    chosen: list[dict] = []
    while rest and len(chosen) < n:
        best = max(rest, key=lambda m: score[m["id"]] - 2.5 * max((taste.sim(m["id"], c["id"]) for c in chosen), default=0))
        chosen.append(best)
        rest = [m for m in rest if m["id"] != best["id"] and not (
            best.get("collection_id") and m.get("collection_id") == best["collection_id"])]
        # Ohne Wunsch höchstens ein alter Bekannter, sonst gewinnen immer dieselben Lieblingsfilme
        if not f["stand"] and known(best):
            rest = [m for m in rest if not known(m)] or rest
    for m in chosen:
        ed = player.best_edition({**m, "editions": editions_for(m, f)})
        out["filme"].append({"m": m, "ausgabe": ed, "personen": [
            {**p, "schaetzung": round(by_person[p["id"]][m["id"]]["wert"]), "eigene": by_person[p["id"]][m["id"]]["eigene"],
             "wie": [taste.movies[o]["title"] for o in by_person[p["id"]][m["id"]]["aehnlich"]]} for p in people]})
    return out
