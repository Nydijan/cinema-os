"""Cinema Mode: begleitet einen aus Cinema OS gestarteten Film – Status für die Oberfläche und Licht.

Es gibt höchstens eine Sitzung. Sie steht in der Datenbank, damit ein Neustart der App sie wieder aufnimmt.
Angefasst werden nur die unter Setup gewählten Lampen. Schaltet jemand selbst, gehört die Lampe bis zum Ende ihm."""
from __future__ import annotations

import asyncio
import json
import logging
import time
from asyncio import sleep as _sleep

from . import ha, player

log = logging.getLogger("cinema_os.kino")

ACTIVE = ("startet", "geoeffnet", "laeuft", "pausiert", "disc")
APPS = {"apple": ("tv", "com.apple.tvwatchlist"), "amazon": ("prime video", "com.amazon.aiv.aivapp")}
TICK = 2
PAUSE_AFTER = 5            # kurze Sprünge beim Umschalten sind keine Pause
SETTLE = 12                # so lange darf eine Lampe brauchen, bis Home Assistant den neuen Zustand meldet
MAX_AGE = 8 * 3600
TEXT = {
    "startet": "Wird gestartet …", "geoeffnet": "Auf dem Apple TV geöffnet. Warte auf die Wiedergabe.",
    "laeuft": "Film läuft", "pausiert": "Pause", "disc": "Disc einlegen und starten",
    "beendet": "Beendet", "fehler": "Start fehlgeschlagen", "unterbrochen": "Start wurde durch einen Neustart unterbrochen",
}


class Kino:
    def __init__(self, db, publish=lambda on: None, clock=time.time):
        self.db, self.publish, self.clock = db, publish, clock
        self.task: asyncio.Task | None = None
        self.stopping = False
        try:
            self.s: dict | None = json.loads(db.meta_get("kino") or "null")
        except ValueError:
            self.s = None

    # ---------- Zustand ----------
    def active(self) -> bool:
        return bool(self.s and self.s["zustand"] in ACTIVE)

    def _set(self, zustand: str, text: str | None = None) -> None:
        self.s["zustand"], self.s["text"] = zustand, text or TEXT[zustand]
        self._save()

    def _save(self) -> None:
        self.db.meta_set("kino", json.dumps(self.s) if self.s else None)

    def visible(self) -> dict | None:
        """Was die Leiste zeigt. Beendetes bleibt sechs Stunden stehen, bis es jemand schließt."""
        if not self.s or self.s.get("weg"):
            return None
        if not self.active() and self.clock() - self.s.get("ende", self.s["beginn"]) > 6 * 3600:
            return None
        return self.s

    # ---------- Start und Ende ----------
    async def begin(self, movie: dict, edition: dict, cfg: dict, link: str | None) -> bool:
        """False, wenn genau dieser Start schon läuft (Doppelklick)."""
        if self.active() and self.s["ausgabe"] == edition["id"] and self.s["zustand"] in ("startet", "disc") \
                and self.clock() - self.s["beginn"] < 30:
            return False
        carry = {}
        if self.active():                                  # Filmwechsel: ursprüngliches Licht weiter merken
            carry = {k: self.s.get(k) for k in ("licht", "sonne")}
            await self._cancel()
        now = self.clock()
        self.s = {"film": movie["id"], "titel": movie["title"], "ausgabe": edition["id"], "quelle": edition["source"],
                  "laufzeit": (movie.get("runtime") or 0) * 60 if movie.get("media") != "tv" else 0,
                  "disc": link is None, "beginn": now, "roh": None, "roh_seit": now, "gespielt": 0, "tick": now,
                  "sicht": list(self.db.view()), "licht": {}, "sonne": None, **carry}
        self._set("disc" if link is None else "startet")
        self.task = asyncio.create_task(self._run(cfg, link))
        return True

    async def _run(self, cfg: dict, link: str | None) -> None:
        if link:
            try:
                await player._run(cfg, link, self.s["quelle"] == "amazon", lambda t: self._set("startet", t))
            except ha.HAError as e:
                log.warning("Start fehlgeschlagen: %s", e)
                await self._finish("fehler", f"Start fehlgeschlagen: {e}")
                return
            self.s["roh_seit"] = self.s["tick"] = self.clock()
            self._set("geoeffnet")
        await self._watch()

    async def _watch(self) -> None:
        while self.active():
            try:
                await self.tick()
            except Exception:                              # Begleitung darf nie am Einzelfehler sterben
                log.exception("Cinema Mode")
            await _sleep(TICK)

    async def _cancel(self) -> None:
        t, self.task = self.task, None
        if t and not t.done() and t is not asyncio.current_task():
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass

    async def stop(self) -> None:
        """Film anhalten und Cinema Mode beenden. Noch ausstehende Startbefehle entfallen."""
        if not self.active() or self.stopping:
            return
        self.stopping = True
        try:
            await self._cancel()
            halted = await self._halt()
            await self._finish("beendet", None if halted else
                               "Cinema Mode beendet. Der Film ließ sich nicht anhalten, bitte mit der Fernbedienung stoppen.")
        finally:
            self.stopping = False

    async def _playing_kind(self, cfg: dict) -> str:
        return self._kind(await ha.state(cfg["apple_media"]))

    async def _halt(self) -> bool:
        """Pause, dann zurück zum Startbildschirm. Läuft etwas anderes, wird nichts gesendet."""
        if self.s["disc"] or self.s["zustand"] == "startet":
            return True
        cfg = player.load(self.db)
        kind = await self._playing_kind(cfg)
        if kind not in ("spielt", "pause"):
            return True
        if kind == "spielt":
            try:
                await ha.call("media_player", "media_pause", {"entity_id": cfg["apple_media"]})
            except ha.HAError as e:
                log.info("Pause: %s", e)
            for _ in range(4):
                await _sleep(1)
                kind = await self._playing_kind(cfg)
                if kind != "spielt":
                    break
        if cfg["apple_remote"] and kind in ("spielt", "pause"):
            try:
                await ha.call("remote", "send_command", {"entity_id": cfg["apple_remote"], "command": "home"})
                if kind == "spielt":
                    await _sleep(2)
                    kind = await self._playing_kind(cfg)
            except ha.HAError as e:
                log.info("Startbildschirm: %s", e)
        return kind != "spielt"

    async def toggle(self, what: str) -> None:
        """Pause und Weiter aus der Leiste. Zustand und Licht folgen, sobald das Apple TV es meldet."""
        if not self.active() or self.stopping or self.s["disc"]:
            return
        cfg = player.load(self.db)
        want, service = ("spielt", "media_pause") if what == "pause" else ("pause", "media_play")
        if await self._playing_kind(cfg) != want:
            return
        try:
            await ha.call("media_player", service, {"entity_id": cfg["apple_media"]})
            self.s["knopf"] = self.clock()                # gewollte Pause: Licht ohne Wartezeit
        except ha.HAError as e:
            self.s["text"] = f"Apple TV reagiert nicht: {e}"

    async def _finish(self, zustand: str, text: str | None = None) -> None:
        self.s["ende"] = self.clock()
        if zustand != "fehler" and not self.s.get("disc") and self.nearly_done():
            self.db.count_view(self.s["film"], 1, tuple(self.s.get("sicht") or ()) or None, dedupe=True)
        self._set(zustand, text)
        await self._restore()
        self._save()

    def dismiss(self) -> None:
        if self.s and not self.active():
            self.s["weg"] = True
            self._save()

    async def manual(self, what: str) -> None:
        """Knöpfe für Discs, der Player meldet nichts."""
        if not self.active() or not self.s["disc"]:
            return
        if what == "laeuft":
            self._set("laeuft")
            await self._dark()
        elif what == "pause":
            self._set("pausiert")
            await self._bright()

    def resume(self) -> None:
        """Nach einem Neustart der App."""
        if not self.active():
            self.publish(False)
            return
        if self.s["zustand"] == "startet":
            self.s["ende"] = self.clock()
            self._set("unterbrochen")
            self.publish(False)
            return
        self.s["tick"] = self.clock()
        self.publish(bool(self.s.get("licht")))
        self.task = asyncio.create_task(self._watch())

    async def shutdown(self) -> None:
        await self._cancel()

    # ---------- Beobachten ----------
    def _kind(self, st: dict | None) -> str:
        state = (st or {}).get("state")
        if state in (None, "unavailable"):
            return "unbekannt"
        if state in ("off", "standby"):
            return "aus"
        if self.s["disc"]:
            return "da"
        if state not in ("playing", "paused"):
            return "leer"
        a = st.get("attributes") or {}
        app = [str(a[k]).lower() for k in ("app_name", "app_id") if a.get(k)]
        if app and not set(app) & set(APPS.get(self.s["quelle"], ())):
            return "fremd"
        return "spielt" if state == "playing" else "pause"

    async def tick(self) -> None:
        s, now, cfg = self.s, self.clock(), player.load(self.db)
        kind = self._kind(await ha.state(cfg["avr"] if s["disc"] else cfg["apple_media"]))
        if kind != s["roh"]:
            s["roh"], s["roh_seit"] = kind, now
        dauer, delta = now - s["roh_seit"], min(now - s["tick"], 10)
        s["tick"] = now
        await self._respect_manual(now)
        if now - s["beginn"] > MAX_AGE:
            return await self._finish("beendet")
        if kind == "aus" and dauer >= (30 if s["disc"] else 10):
            return await self._finish("beendet", "Receiver ist aus" if s["disc"] else "Apple TV ist aus")
        if s["disc"]:
            return self._save()
        z = s["zustand"]
        if z == "geoeffnet":
            if kind == "spielt" and dauer >= TICK:
                self._set("laeuft")
                await self._dark()
            elif now - s["beginn"] > 20 * 60:
                await self._finish("beendet", "Keine Wiedergabe erkannt")
            return
        if kind == "fremd" and dauer >= 20:
            return await self._finish("beendet", "Andere App geöffnet")
        if z == "laeuft":
            if kind == "spielt":
                s["gespielt"] += delta
            elif kind in ("pause", "leer") and (dauer >= PAUSE_AFTER or (kind == "pause" and now - s.get("knopf", 0) < 15)):
                if kind == "leer" and self.nearly_done():
                    return await self._finish("beendet", "Film zu Ende")
                self._set("pausiert")
                await self._bright()
        elif z == "pausiert":
            if kind == "spielt":
                self._set("laeuft")
                await self._dark()
            elif (kind == "leer" and (dauer >= 600 or self.nearly_done())) or (kind == "pause" and dauer >= 3600):
                return await self._finish("beendet")
        self._save()

    def nearly_done(self) -> bool:
        return bool(self.s["laufzeit"]) and self.s["gespielt"] >= .8 * self.s["laufzeit"]

    # ---------- Licht ----------
    def _lamps(self) -> tuple[list[str], str, dict]:
        cfg = player.load(self.db)
        if not cfg["kino_licht"]:
            return [], "", cfg
        return [e for e in cfg["kino_aus"].split(",") if e], cfg["kino_pause"], cfg

    async def _take(self) -> None:
        """Ausgangszustand merken, bevor die erste Lampe geschaltet wird."""
        off, pause, _ = self._lamps()
        for eid in dict.fromkeys(off + ([pause] if pause else [])):
            if eid in self.s["licht"]:
                continue
            st = await ha.state(eid)
            if not st or st["state"] not in ("on", "off"):
                continue
            a = st.get("attributes") or {}
            self.s["licht"][eid] = {
                "an": st["state"] == "on", "frei": False, "soll": None, "seit": 0,
                "weich": bool((a.get("supported_features") or 0) & 32),
                "attr": {k: a[k] for k in ("brightness", "color_mode", "color_temp_kelvin", "hs_color") if a.get(k) is not None}}
        if self.s["licht"] and not self.s.get("sonne"):
            self.s["sonne"] = ((await ha.state("sun.sun")) or {}).get("state")
        self._save()
        self.publish(bool(self.s["licht"]))

    async def _switch(self, eid: str, pct: int) -> None:
        lamp = self.s["licht"].get(eid)
        if not lamp or lamp["frei"]:
            return
        data = {"entity_id": eid, **({"transition": 2} if lamp["weich"] else {})}
        try:
            if pct:
                await ha.call("light", "turn_on", {**data, "brightness_pct": pct})
            else:
                await ha.call("light", "turn_off", data)
            lamp["soll"], lamp["seit"] = pct, self.clock()
        except ha.HAError as e:
            log.info("Licht %s: %s", eid, e)

    async def _dark(self) -> None:
        await self._take()
        off, pause, _ = self._lamps()
        for eid in off:
            await self._switch(eid, 0)
        if pause and pause not in off and (self.s["licht"].get(pause) or {}).get("soll") is not None:
            await self._put_back(pause, self.s["licht"][pause])    # Pausenlicht, das im Film sonst anbleiben darf
        self._save()

    async def _bright(self) -> None:
        await self._take()
        _, pause, cfg = self._lamps()
        if pause:
            await self._switch(pause, max(1, cfg["kino_pause_pct"]))
        self._save()

    async def _respect_manual(self, now: float) -> None:
        for eid, lamp in self.s["licht"].items():
            if lamp["frei"] or lamp["soll"] is None or now - lamp["seit"] < SETTLE:
                continue
            st = await ha.state(eid)
            if not st or st["state"] not in ("on", "off"):
                continue
            on, pct = st["state"] == "on", ((st.get("attributes") or {}).get("brightness") or 0) / 2.55
            if on != bool(lamp["soll"]) or (on and abs(pct - lamp["soll"]) > 7):
                lamp["frei"] = True
                log.info("Licht %s wurde von Hand geschaltet und bleibt so", eid)

    async def _put_back(self, eid: str, lamp: dict) -> None:
        a, data = lamp["attr"], {"entity_id": eid, **({"transition": 2} if lamp["weich"] else {})}
        try:
            if not lamp["an"]:
                await ha.call("light", "turn_off", data)
            else:
                if a.get("brightness"):
                    data["brightness"] = a["brightness"]
                if a.get("color_mode") == "color_temp" and a.get("color_temp_kelvin"):
                    data["color_temp_kelvin"] = a["color_temp_kelvin"]
                elif a.get("color_mode") in ("hs", "xy", "rgb") and a.get("hs_color"):
                    data["hs_color"] = a["hs_color"]
                await ha.call("light", "turn_on", data)
            lamp["soll"], lamp["seit"] = None, self.clock()
        except ha.HAError as e:
            log.info("Licht %s: %s", eid, e)

    async def _restore(self) -> None:
        """Licht wie vorher. Wurde es inzwischen Abend oder Morgen, gilt, was jetzt sein soll."""
        lamps, before = self.s["licht"], self.s.get("sonne")
        if lamps:
            await self._respect_manual(self.clock())
            after = ((await ha.state("sun.sun")) or {}).get("state")
            night = player.load(self.db)["kino_nacht_pct"]
            off = self._lamps()[0]
            for eid, lamp in lamps.items():
                if lamp["frei"] or lamp["soll"] is None:
                    continue
                if night and eid in off and before == "above_horizon" and after == "below_horizon" and not lamp["an"]:
                    await self._switch(eid, night)
                elif night and eid in off and before == "below_horizon" and after == "above_horizon":
                    await self._switch(eid, 0)
                else:
                    await self._put_back(eid, lamp)
        self.s["licht"], self.s["sonne"] = {}, None
        self.publish(False)
