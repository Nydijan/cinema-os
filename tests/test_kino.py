"""Cinema Mode mit simuliertem Wohnzimmer – es wird nie ein echtes Gerät angesprochen."""
import asyncio
import json

import pytest

from test_app import client  # noqa: F401

TV, AVR, WZ, EZ, AMB = "media_player.atv", "media_player.avr", "light.wz", "light.ez", "light.amb"


class Haus:
    """Kleines Home Assistant: Zustände, Dienste, Uhr."""
    def __init__(self):
        self.t = 1_000_000.0
        self.fail = set()
        self.calls = []
        self.st = {TV: ("off", {}), AVR: ("on", {}), "sun.sun": ("above_horizon", {}),
                   WZ: ("on", {"brightness": 128, "color_mode": "color_temp", "color_temp_kelvin": 2700, "supported_features": 36}),
                   EZ: ("off", {"supported_features": 36}), AMB: ("on", {"brightness": 60, "color_mode": "hs", "hs_color": [280, 90]})}

    async def state(self, eid):
        s = self.st.get(eid)
        return {"state": s[0], "attributes": s[1]} if s else None

    async def call(self, domain, service, data, response=False, timeout=15):
        from app import ha
        if (domain, service) in self.fail:
            raise ha.HAError("geht nicht")
        self.calls.append((domain, service, data))
        if domain == "light":
            eid, (state, a) = data["entity_id"], self.st[data["entity_id"]]
            a = dict(a)
            if service == "turn_on":
                if "brightness_pct" in data:
                    a["brightness"] = round(data["brightness_pct"] * 2.55)
                a.update({k: v for k, v in data.items() if k in ("brightness", "color_temp_kelvin", "hs_color")})
            else:
                a.pop("brightness", None)
            self.st[eid] = ("on" if service == "turn_on" else "off", a)

    def tv(self, state, app="TV"):
        self.st[TV] = (state, {"app_name": app} if app else {})

    def licht(self, eid):
        s, a = self.st[eid]
        return round(a.get("brightness", 0) / 2.55) if s == "on" else 0


@pytest.fixture()
def kino(client, monkeypatch):  # noqa: F811
    from app import ha, player
    from app.kino import Kino
    haus, db = Haus(), client.main.db
    monkeypatch.setattr(ha, "state", haus.state)
    monkeypatch.setattr(ha, "call", haus.call)
    db.meta_set("player", json.dumps({"apple_media": TV, "apple_remote": "remote.atv", "avr": AVR, "avr_input_apple": "Apple TV",
                                      "avr_input_disc": "UHD", "kino_licht": True, "kino_aus": f"{WZ},{EZ}", "kino_pause": WZ,
                                      "kino_pause_pct": 10, "kino_nacht_pct": 10, "wake_wait": 0}))
    pub = []
    k = Kino(db, pub.append, clock=lambda: haus.t)
    mid = db.add_movie({"title": "Testfilm", "runtime": 100})
    k.film = db.get_movie(mid)
    k.eds = {s: {"id": i, "source": s} for i, s in enumerate(("apple", "amazon", "bluray"), 1)}
    k.haus, k.pub, k.dbx = haus, pub, db

    async def lauf(sek, schritt=2):
        for _ in range(int(sek / schritt)):
            haus.t += schritt
            if k.active():
                await k.tick()
    k.lauf = lauf

    async def auf(quelle="apple"):
        """Sitzung direkt nach dem Senden des Links, ohne Hintergrundaufgabe."""
        async def nichts(*a):
            return None
        monkeypatch.setattr(k, "_run", nichts)
        await k.begin(k.film, k.eds[quelle], player.load(db), None if quelle == "bluray" else "https://link")
        if quelle != "bluray":
            k._set("geoeffnet")
    k.auf = auf
    return k


def test_whole_evening(kino):
    h = kino.haus

    async def go():
        await kino.auf()
        h.tv("idle", "YouTube"); await kino.lauf(30)
        assert kino.s["zustand"] == "geoeffnet" and h.licht(WZ) == 50                 # Öffnen allein schaltet kein Licht
        h.tv("playing"); await kino.lauf(6)
        assert kino.s["zustand"] == "laeuft" and (h.licht(WZ), h.licht(EZ)) == (0, 0) and kino.pub[-1] is True
        assert h.licht(AMB) == 24                                                       # nicht ausgewählt, unberührt
        h.tv("paused"); await kino.lauf(2); h.tv("playing"); await kino.lauf(4)        # kurzer Sprung ist keine Pause
        assert kino.s["zustand"] == "laeuft" and h.licht(WZ) == 0
        h.tv("paused"); await kino.lauf(10)
        assert kino.s["zustand"] == "pausiert" and h.licht(WZ) == 10 and h.licht(EZ) == 0
        await kino.lauf(300); h.tv("playing"); await kino.lauf(4)
        assert kino.s["zustand"] == "laeuft" and h.licht(WZ) == 0
        await kino.lauf(5400); h.tv("idle", None); await kino.lauf(10)
        assert kino.s["zustand"] == "beendet" and kino.s["gespielt"] > 5000
        assert h.licht(WZ) == 50 and h.st[WZ][1]["color_temp_kelvin"] == 2700 and h.licht(EZ) == 0
        assert kino.pub[-1] is False and kino.visible()
        kino.dismiss()
        assert not kino.visible()
    asyncio.run(go())


def test_sunset_during_film_brings_night_light(kino):
    h = kino.haus

    async def go():
        h.st[WZ] = ("off", {})
        await kino.auf(); h.tv("playing"); await kino.lauf(60)
        h.st["sun.sun"] = ("below_horizon", {})
        await kino.lauf(60); h.tv("off", None); await kino.lauf(14)
        assert kino.s["zustand"] == "beendet" and (h.licht(WZ), h.licht(EZ)) == (10, 10)
        # und über Nacht bis zum Morgen: das Nachtlicht kommt nicht zurück
        await kino.auf(); h.tv("playing"); await kino.lauf(60)
        h.st["sun.sun"] = ("above_horizon", {})
        await kino.lauf(10); await kino.stop()
        assert (h.licht(WZ), h.licht(EZ)) == (0, 0)
    asyncio.run(go())


def test_manual_light_wins(kino):
    h = kino.haus

    async def go():
        await kino.auf(); h.tv("playing"); await kino.lauf(30)
        h.st[WZ] = ("on", {"brightness": 200}); await kino.lauf(4)                     # jemand macht Licht
        h.tv("paused"); await kino.lauf(20); h.tv("playing"); await kino.lauf(20)
        assert h.licht(WZ) == 78 and h.licht(EZ) == 0
        await kino.stop()
        assert h.licht(WZ) == 78 and h.licht(EZ) == 0
    asyncio.run(go())


def test_other_app_and_live_tv_do_nothing(kino):
    h = kino.haus

    async def go():
        await kino.auf(); h.tv("playing", "MagentaTV"); await kino.lauf(120)
        assert kino.s["zustand"] == "geoeffnet" and h.licht(WZ) == 50 and not [c for c in h.calls if c[0] == "light"]
        h.tv("playing", "TV"); await kino.lauf(10); h.tv("playing", "MagentaTV"); await kino.lauf(10)
        assert kino.s["zustand"] == "laeuft"
        await kino.lauf(20)
        assert kino.s["zustand"] == "beendet" and h.licht(WZ) == 50
        await kino.auf("amazon"); h.tv("playing", "Prime Video"); await kino.lauf(6)
        assert kino.s["zustand"] == "laeuft"
        await kino.auf("apple"); h.tv("idle", None); await kino.lauf(1300)              # nie gestartet
        assert kino.s["zustand"] == "beendet" and h.licht(WZ) == 50
    asyncio.run(go())


def test_film_switch_keeps_original_light(kino):
    h = kino.haus

    async def go():
        await kino.auf(); h.tv("playing"); await kino.lauf(20)
        await kino.auf("amazon"); h.tv("playing", "Prime Video"); await kino.lauf(20)
        await kino.stop()
        assert h.licht(WZ) == 50
    asyncio.run(go())


def test_ha_outage_and_light_errors(kino):
    h = kino.haus

    async def go():
        await kino.auf(); h.tv("playing"); await kino.lauf(20)
        tv = h.st.pop(TV); await kino.lauf(300)                                        # Home Assistant startet neu
        assert kino.s["zustand"] == "laeuft" and h.licht(WZ) == 0
        h.st[TV] = tv; await kino.lauf(10)
        h.fail = {("light", "turn_on")}; h.tv("paused"); await kino.lauf(20)
        assert kino.s["zustand"] == "pausiert"
        h.fail = set(); await kino.stop()
        assert h.licht(WZ) == 50
    asyncio.run(go())


def test_app_restart_resumes(kino):
    from app.kino import Kino
    h = kino.haus

    async def go():
        await kino.auf(); h.tv("playing"); await kino.lauf(20)
        pub = []
        neu = Kino(kino.dbx, pub.append, clock=lambda: h.t)
        neu.resume()
        assert neu.active() and pub == [True]
        await neu.shutdown()
        assert neu.active()                                                             # Beenden der App beendet nicht den Film
        h.t += 30; await neu.stop()
        assert h.licht(WZ) == 50 and pub[-1] is False
        await kino.auf(); kino._set("startet")
        weg = Kino(kino.dbx, pub.append, clock=lambda: h.t); weg.resume()
        assert weg.s["zustand"] == "unterbrochen" and not weg.active()
    asyncio.run(go())


def test_disc_buttons(kino):
    h = kino.haus

    async def go():
        await kino.auf("bluray"); await kino.lauf(60)
        assert kino.s["zustand"] == "disc" and h.licht(WZ) == 50
        await kino.manual("laeuft"); assert h.licht(WZ) == 0
        await kino.lauf(4000); await kino.manual("pause"); assert h.licht(WZ) == 10
        h.st[AVR] = ("off", {}); await kino.lauf(40)
        assert kino.s["zustand"] == "beendet" and h.licht(WZ) == 50
    asyncio.run(go())


def test_light_off_by_setting(kino):
    from app import player

    async def go():
        cfg = player.load(kino.dbx); cfg["kino_licht"] = False
        kino.dbx.meta_set("player", json.dumps(cfg))
        await kino.auf(); kino.haus.tv("playing"); await kino.lauf(20)
        kino.haus.tv("paused"); await kino.lauf(20); await kino.stop()
        assert not [c for c in kino.haus.calls if c[0] == "light"] and True not in kino.pub
    asyncio.run(go())


def test_real_start_double_click_cancel_and_error(client, monkeypatch):  # noqa: F811
    from app import ha, player
    from app.kino import Kino
    h, db = Haus(), client.main.db
    monkeypatch.setattr(ha, "state", h.state); monkeypatch.setattr(ha, "call", h.call)
    db.meta_set("player", json.dumps({"apple_media": TV, "avr": AVR, "avr_input_apple": "Apple TV", "wake_wait": 1}))
    film, ed = {"id": 1, "title": "F", "runtime": 90}, {"id": 5, "source": "apple", "deep_link": "https://tv.apple.com/x", "kind": "kauf"}

    async def go():
        k = Kino(db)
        assert await player.start(db, film, ed, k) == "Wird gestartet …"
        assert await player.start(db, film, ed, k) == "Startet schon …"
        await asyncio.sleep(.1); await k.stop(); await asyncio.sleep(1.2)
        assert not [c for c in h.calls if c[1] == "play_media"]                         # Abbruch in der Wartezeit
        assert len([c for c in h.calls if c[1] == "turn_on"]) == 1
        h.fail = {("media_player", "turn_on")}
        await player.start(db, film, ed, k); await asyncio.sleep(.1)
        assert k.s["zustand"] == "fehler" and "geht nicht" in k.s["text"]
        await k.shutdown()
    asyncio.run(go())


def test_bar_settings_sensor_and_vhs(client):  # noqa: F811
    from app import player
    from app.mqtt import discovery_messages
    assert dict(discovery_messages())["homeassistant/binary_sensor/cinema_os/film_laeuft/config"]["default_entity_id"] \
        == "binary_sensor.cinema_os_film_laeuft"
    db, kino = client.main.db, client.main.kino
    assert "kinobar" not in client.get("/kino").text
    client.post("/einstellungen/wiedergabe", data={"kino_form": "1", "kino_licht": "1", "kino_aus": ["light.a", "light.b", "", "light.a", "x"],
                                                   "kino_pause": "light.a", "kino_pause_pct": "40", "kino_nacht_pct": "10"})
    cfg = player.load(db)
    assert cfg["kino_aus"] == "light.a,light.b" and cfg["kino_pause_pct"] == 40 and cfg["kino_licht"] is True
    page = client.get("/einstellungen").text
    assert page.count('<div class="lampe">') == 3 and "light.b (nicht gefunden)" in page       # zwei gewählte und die Vorlage
    client.post("/einstellungen/wiedergabe", data={"kino_form": "1"})
    assert player.load(db)["kino_aus"] == "" and player.load(db)["kino_licht"] is False
    m = db.add_movie({"title": "Bandsalat"})
    client.post(f"/film/{m}/ausgabe", data={"source": "vhs", "video": "SD"})
    page = client.get(f"/film/{m}").text
    assert "VHS" in page and "/abspielen" not in page and db.stats()["physical"] == 1
    kino.s = {"film": m, "titel": "Bandsalat", "ausgabe": 1, "zustand": "beendet", "text": "Beendet", "beginn": kino.clock(),
              "gespielt": 5000, "disc": False, "licht": {}}
    assert "Heute gesehen" in client.get("/kino").text
    assert "kinobar" not in client.post("/kino/gesehen").text and db.get_movie(m)["watched_at"]


def test_bar_really_stops_and_pauses(kino, monkeypatch):
    from app import ha, kino as kmod
    h, base, reagiert = kino.haus, kino.haus.call, [True]

    async def call(domain, service, data, **k):
        await base(domain, service, data, **k)
        if reagiert[0] and service in ("media_pause", "media_play"):
            h.tv("paused" if service == "media_pause" else "playing")

    async def schnell(sek):
        h.t += sek
    monkeypatch.setattr(ha, "call", call); monkeypatch.setattr(kmod, "_sleep", schnell)
    tv = lambda: [(c[1], c[2].get("command")) for c in h.calls if c[0] in ("media_player", "remote")]  # noqa: E731

    async def go():
        await kino.auf(); h.tv("playing"); await kino.lauf(6)
        await kino.toggle("pause"); await kino.lauf(2)
        assert kino.s["zustand"] == "pausiert" and h.licht(WZ) == 10                    # Licht ohne Wartezeit
        await kino.toggle("laeuft"); await kino.lauf(4)
        assert kino.s["zustand"] == "laeuft" and h.licht(WZ) == 0
        h.calls.clear(); await kino.stop()
        assert tv() == [("media_pause", None), ("send_command", "home")]
        assert kino.s["zustand"] == "beendet" and kino.s["text"] == "Beendet" and h.licht(WZ) == 50

        await kino.auf(); h.tv("playing"); await kino.lauf(6)                          # Apple TV reagiert nicht
        reagiert[0] = False; await kino.stop()
        assert "nicht anhalten" in kino.s["text"] and not kino.active()

        reagiert[0] = True
        await kino.auf(); h.tv("playing"); await kino.lauf(6)                          # inzwischen läuft YouTube
        h.tv("playing", "YouTube"); h.calls.clear(); await kino.toggle("pause"); await kino.stop()
        assert tv() == [] and not kino.active()

        await kino.auf("bluray"); h.calls.clear(); await kino.stop()
        assert tv() == []
    asyncio.run(go())


def test_bar_buttons(client):  # noqa: F811
    kino, m = client.main.kino, client.main.db.add_movie({"title": "Leiste"})
    for zustand, disc, da, weg in (("laeuft", False, (">Pause<", ">Beenden<"), (">Weiter<",)), ("pausiert", False, (">Weiter<", ">Beenden<"), (">Pause<",)),
                                   ("geoeffnet", False, (">Abbrechen<",), (">Pause<", ">Beenden<")), ("laeuft", True, (">Pause<", ">Fertig<"), (">Beenden<",))):
        kino.s = {"film": m, "titel": "Leiste", "ausgabe": 1, "zustand": zustand, "text": "", "beginn": kino.clock(), "disc": disc, "gespielt": 0, "licht": {}}
        page = client.get("/kino").text
        assert all(x in page for x in da) and not any(x in page for x in weg), zustand
    kino.s = None
