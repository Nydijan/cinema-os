# Cinema OS

Deine Filmsammlung in Home Assistant: digitale Käufe von Apple TV und Prime Video, später auch Blu-ray, UHD und DVD.

## Einrichtung

1. **TMDB-Token eintragen:** Auf themoviedb.org unter Einstellungen → API den langen **Read Access Token** kopieren und hier unter **Konfiguration** bei `tmdb_token` einfügen. Ohne Token lassen sich Filme nur von Hand anlegen.
2. **Sprache und Region:** Standard ist `de-DE` und `DE`.
3. App starten. Cinema OS erscheint in der Seitenleiste.

## Sensoren

Läuft der Mosquitto-Broker, legt Cinema OS automatisch ein Gerät „Cinema OS“ mit diesen Sensoren an:

| Entität | Inhalt |
| --- | --- |
| `sensor.cinema_os_movies` | Anzahl gekaufter Filme |
| `sensor.cinema_os_apple_movies` | Käufe bei Apple TV |
| `sensor.cinema_os_prime_movies` | Käufe bei Prime Video |
| `sensor.cinema_os_physical_movies` | Filme auf Disc |
| `sensor.cinema_os_4k_movies` | Filme in 4K |
| `sensor.cinema_os_unwatched_movies` | Ungesehene Filme |
| `sensor.cinema_os_pending_imports` | Einträge mit offenem Kauf/Leihe |
| `sensor.cinema_os_collection_value` | Summe bekannter Kaufpreise |
| `sensor.cinema_os_latest_movie` | Letzter Filmkauf, Attribut `anbieter` |

Leihfilme zählen nicht zur Sammlung.

## Datensicherung

Die Datenbank liegt in `/data` und ist in jedem Home-Assistant-Backup enthalten. Unter **Setup** gibt es zusätzlich einen Export als JSON-Datei, der sich wieder einspielen lässt.

## Datenquelle

Filmdaten und Bilder stammen von TMDB. Dieses Produkt nutzt die TMDB-API, ist aber nicht von TMDB unterstützt oder zertifiziert.
