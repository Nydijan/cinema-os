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

## Mail-Import

Cinema OS liest Kaufbelege aus deinem Postfach und trägt die Filme ein:

- **Apple** (Rechnungen von apple.com): Käufe und Leihfilme werden direkt übernommen.
- **Prime Video** (primevideo.com): Amazon nennt nicht, ob gekauft oder geliehen. Diese Filme landen in der Prüfliste.
- **Amazon-Bestellungen** (bestellbestaetigung@amazon.de): Blu-rays, 4K UHDs und DVDs werden erkannt, andere Artikel übersprungen.

Postfach eintragen in Cinema OS unter **Setup → Postfächer**: Anzeigename, IMAP-Server (z. B. `imap.web.de`), Port 993, Benutzer, Passwort und Ordner (`INBOX`). Die Zugangsdaten liegen nur im privaten Datenordner der App und werden nach dem Speichern nicht mehr angezeigt. Am besten ein App-Passwort des Mailanbieters verwenden.

Ältere Versionen haben die Postfächer in der App-Konfiguration von Home Assistant gespeichert. Dort sind sie für Admins und Verwaltungswerkzeuge im Klartext lesbar. Cinema OS übernimmt sie beim ersten Start automatisch; danach die Einträge in der Konfiguration löschen.

Bei web.de und GMX muss der IMAP-Zugriff in den Postfach-Einstellungen eingeschaltet sein. Cinema OS liest nur, es verändert, verschiebt oder markiert keine Mails.
`mail_since` legt fest, ab welchem Datum Belege gelesen werden. Mails werden standardmäßig nur abgerufen, wenn du in der Prüfliste auf „Abrufen“ klickst. Wer einen festen Takt möchte, trägt bei `mail_interval` den Abstand in Minuten ein (mindestens 10, `0` = nur auf Knopfdruck).
