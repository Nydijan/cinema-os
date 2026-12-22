"""Sensoren in Home Assistant über MQTT Discovery."""
import json
import logging
import os
import threading

import httpx

log = logging.getLogger("cinema_os.mqtt")

STATE_TOPIC = "cinema_os/state"
AVAIL_TOPIC = "cinema_os/status"
KINO_TOPIC = "cinema_os/film_laeuft"
DEVICE = {
    "identifiers": ["cinema_os"],
    "name": "Cinema OS",
    "manufacturer": "Cinema OS",
    "model": "Home-Assistant-App",
}
SENSORS = {
    "movies": ("Filme", "mdi:movie-open", "Filme"),
    "apple_movies": ("Apple-Käufe", "mdi:apple", "Filme"),
    "prime_movies": ("Prime-Käufe", "mdi:amazon", "Filme"),
    "physical_movies": ("Discs", "mdi:disc", "Filme"),
    "4k_movies": ("4K-Filme", "mdi:ultra-high-definition", "Filme"),
    "unwatched_movies": ("Ungesehen", "mdi:eye-off", "Filme"),
    "pending_imports": ("Zu prüfen", "mdi:inbox-arrow-down", None),
    "collection_value": ("Sammlungswert", "mdi:cash", "€"),
    "latest_movie": ("Letzter Filmkauf", "mdi:new-box", None),
    "last_sync": ("Letzte Synchronisierung", "mdi:email-sync", None),
}


def supervisor_token() -> str | None:
    """Token aus der Umgebung oder aus der s6-Umgebungsdatei des Basis-Images."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if token:
        return token
    for path in ("/run/s6/container_environment/SUPERVISOR_TOKEN", "/var/run/s6/container_environment/SUPERVISOR_TOKEN"):
        try:
            return open(path).read().strip() or None
        except OSError:
            continue
    return None


def supervisor_mqtt() -> dict | None:
    """Zugangsdaten des Mosquitto-Brokers vom Supervisor holen."""
    token = supervisor_token()
    if not token:
        log.info("Kein Supervisor-Token gefunden, Sensoren bleiben aus")
        return None
    try:
        r = httpx.get("http://supervisor/services/mqtt", timeout=5,
                      headers={"Authorization": f"Bearer {token}"})
        r.raise_for_status()
        data = r.json().get("data")
        log.info("MQTT-Broker vom Supervisor: %s:%s", data.get("host"), data.get("port"))
        return data
    except (httpx.HTTPError, ValueError) as e:
        log.info("Kein MQTT-Dienst verfügbar: %s", e)
        return None


def state_payload(stats: dict) -> dict:
    return {
        "movies": stats["movies"],
        "apple_movies": stats["apple"],
        "prime_movies": stats["amazon"],
        "physical_movies": stats["physical"],
        "4k_movies": stats["uhd"],
        "unwatched_movies": stats["unwatched"],
        "pending_imports": stats["pending"],
        "collection_value": stats["value"],
        "latest_movie": stats["latest_title"] or "–",
        "latest_source": stats["latest_source"],
        "last_sync": stats.get("last_sync"),
        "sync_error": "ON" if stats.get("sync_error") else "OFF",
        "sync_error_text": stats.get("sync_error"),
    }


def discovery_messages() -> list[tuple[str, dict]]:
    msgs = []
    for key, (name, icon, unit) in SENSORS.items():
        cfg = {
            "name": name,
            "unique_id": f"cinema_os_{key}",
            "default_entity_id": f"sensor.cinema_os_{key}",
            "state_topic": STATE_TOPIC,
            "value_template": "{{ value_json['%s'] }}" % key,
            "availability_topic": AVAIL_TOPIC,
            "icon": icon,
            "device": DEVICE,
        }
        if unit:
            cfg["unit_of_measurement"] = unit
            cfg["state_class"] = "measurement"
        if key == "collection_value":
            cfg["device_class"] = "monetary"
            cfg.pop("state_class")
        if key == "last_sync":
            cfg["device_class"] = "timestamp"
            cfg["value_template"] = "{{ value_json.last_sync or None }}"
        if key == "latest_movie":
            cfg["json_attributes_topic"] = STATE_TOPIC
            cfg["json_attributes_template"] = "{{ {'anbieter': value_json.latest_source} | tojson }}"
        msgs.append((f"homeassistant/sensor/cinema_os/{key}/config", cfg))
    msgs.append(("homeassistant/binary_sensor/cinema_os/sync_error/config", {
        "name": "Synchronisierungsfehler", "unique_id": "cinema_os_sync_error",
        "default_entity_id": "binary_sensor.cinema_os_sync_error", "device_class": "problem",
        "state_topic": STATE_TOPIC, "value_template": "{{ value_json.sync_error }}",
        "json_attributes_topic": STATE_TOPIC,
        "json_attributes_template": "{{ {'fehler': value_json.sync_error_text} | tojson }}",
        "availability_topic": AVAIL_TOPIC, "device": DEVICE}))
    msgs.append(("homeassistant/binary_sensor/cinema_os/film_laeuft/config", {
        "name": "Film läuft", "unique_id": "cinema_os_film_laeuft",
        "default_entity_id": "binary_sensor.cinema_os_film_laeuft", "icon": "mdi:theater",
        "state_topic": KINO_TOPIC, "availability_topic": AVAIL_TOPIC, "device": DEVICE}))
    return msgs


class Publisher:
    def __init__(self):
        self.client = None
        self.ready = threading.Event()
        self._last = None
        self._kino = False

    def start(self, stats_fn):
        creds = supervisor_mqtt()
        if not creds:
            return
        import paho.mqtt.client as mqtt

        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="cinema_os")
        if creds.get("username"):
            c.username_pw_set(creds["username"], creds.get("password"))
        c.will_set(AVAIL_TOPIC, "offline", retain=True)

        def on_connect(client, userdata, flags, reason_code, properties=None):
            if reason_code.is_failure:
                log.warning("MQTT-Anmeldung abgelehnt: %s", reason_code)
                return
            for topic, cfg in discovery_messages():
                client.publish(topic, json.dumps(cfg), retain=True)
            client.publish(AVAIL_TOPIC, "online", retain=True)
            client.publish(KINO_TOPIC, "ON" if self._kino else "OFF", retain=True)
            self.ready.set()
            self.publish(stats_fn())
            log.info("MQTT verbunden, %d Sensoren angemeldet", len(SENSORS))

        c.on_connect = on_connect
        try:
            c.connect_async(creds["host"], int(creds.get("port", 1883)))
            c.loop_start()
            self.client = c
        except Exception as e:  # noqa: BLE001 – Sensoren sind optional
            log.warning("MQTT-Verbindung fehlgeschlagen: %s", e)

    def publish(self, stats: dict):
        if not self.client or not self.ready.is_set():
            return
        payload = json.dumps(state_payload(stats))
        if payload != self._last:
            self.client.publish(STATE_TOPIC, payload, retain=True)
            self._last = payload

    def publish_kino(self, on: bool):
        """An, solange Cinema OS das Licht für einen Film steuert (Bedingung für eigene Automationen)."""
        self._kino = on
        if self.client and self.ready.is_set():
            self.client.publish(KINO_TOPIC, "ON" if on else "OFF", retain=True)

    def stop(self):
        if self.client:
            self.client.publish(AVAIL_TOPIC, "offline", retain=True)
            self.client.loop_stop()
            self.client.disconnect()
