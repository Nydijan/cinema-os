# Cinema OS

Home-Assistant-App für die eigene Filmsammlung und das Heimkino. Cinema OS führt Filme und Serien aus allen Quellen in einer Sammlung zusammen: Käufe bei Apple TV und Prime Video, Blu-rays, 4K UHDs, DVDs und alte Kassetten. Ein Klick auf „Abspielen“ startet den Film im Heimkino.

## Funktionen

**Sammlung**
- Filme und Serien mit Postern, Trailern, Besetzung und Inhaltsangabe von TMDB
- Mehrere Versionen pro Titel: Streaming-Kauf, Blu-ray, UHD, DVD, Steelbook, Schnittfassung, Staffel, Notiz
- Filter nach Quelle, Genre und Art (Film oder Serie), dazu Suche und Sortierung
- Wertungen von IMDb, Rotten Tomatoes und Metacritic über OMDb (optional)
- „Gesehen“-Markierung

**Ordnen**
- Eigene Kategorien. Bis zu drei davon erscheinen auf der Startseite, alle stehen in der Seitenleiste.
- Filmreihen erkennt Cinema OS selbst über TMDB. Die Seite einer Reihe zeigt alle Teile in der richtigen Reihenfolge, auch die fehlenden.
- Eigene Universen fassen mehrere Reihen, Filme und Serien zusammen, zum Beispiel Marvel. Jedes Universum kann ein eigenes Titelbild bekommen.
- In der Sammlung lassen sich Reihen und Universen zu je einer Kachel zusammenfassen.

**Erfassen**
- Suche bei TMDB mit Vorschau
- Mail-Import von Kaufbelegen (Apple, Prime Video, Amazon-Bestellungen) mit Prüfliste
- Barcode-Scan per Kamera oder Foto
- Regalfoto oder Titelliste: Eine KI-Aufgabe in Home Assistant liest die Titel. Vor dem Import kannst du sie prüfen und korrigieren.
- Boxen und Sammelausgaben auf einzelne Filme aufteilen, falsche Treffer neu zuordnen

**Heimkino**
- „Abspielen“ schaltet über Home Assistant Apple TV, Fernseher und Receiver ein. Danach öffnet Cinema OS den Film direkt in der Apple-TV-App oder in Prime Video. Bei Discs schaltet der Receiver auf den Disc-Eingang.
- Abspiel-Links findet Cinema OS selbst. Fehlt einer, lässt er sich pro Version von Hand eintragen.

**Home Assistant**
- Sensoren über MQTT, zum Beispiel Anzahl der Filme, 4K, ungesehen, Wert der Sammlung und letzter Kauf
- Läuft über Ingress in der Seitenleiste von Home Assistant, ohne eigenen Port
- Datenbank im App-Datenordner. Sie ist in jedem Backup von Home Assistant enthalten, ein JSON-Export gibt es zusätzlich.

## Installation

1. In Home Assistant: **Einstellungen → Apps → App Store → ⋮ → Repositories**
2. Die URL dieses Repositorys eintragen: `https://github.com/Nydijan/cinema-os`
3. **Cinema OS** installieren, den TMDB-Token in der Konfiguration eintragen und starten

Was optional dazukommt (OMDb, Postfächer, Wiedergabegeräte, KI-Aufgabe), steht in [cinema_os/DOCS.md](cinema_os/DOCS.md). Alle Änderungen stehen im [Changelog](cinema_os/CHANGELOG.md).

## Datenschutz

Cinema OS speichert keine Zugangsdaten zu Apple oder Amazon. Kaufbelege kannst du als Datei hochladen, ganz ohne Zugang zum Postfach, oder einmalig abrufen, ohne dass das Passwort gespeichert wird. Nur wenn du ein Postfach dauerhaft einrichtest, liegen dessen Zugangsdaten im privaten Datenordner der App. Mehr dazu in der [Dokumentation](cinema_os/DOCS.md#mail-import). API-Schlüssel trägst du in der Konfiguration der App ein.

## Entwicklung

```bash
pip install -r cinema_os/requirements.txt pytest
python -m pytest tests
cd cinema_os && CINEMA_DATA=./devdata TMDB_TOKEN=... uvicorn app.main:app --reload --port 8099
```

Aufbau: FastAPI, Jinja2 und HTMX, Daten in SQLite. Die App läuft als Home-Assistant-Add-on auf dem Basis-Image für Python.

## Datenquellen

Film- und Seriendaten sowie Bilder stammen von [TMDB](https://www.themoviedb.org). Dieses Produkt nutzt die TMDB-API, ist aber nicht von TMDB unterstützt oder zertifiziert. Wertungen stammen optional von [OMDb](https://www.omdbapi.com).
