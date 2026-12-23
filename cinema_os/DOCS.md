# Cinema OS

Deine Film- und Seriensammlung in Home Assistant: Käufe bei Apple TV und Prime Video, Blu-rays, 4K UHDs, DVDs und mehr.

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
| `binary_sensor.cinema_os_film_laeuft` | An, solange Cinema OS das Licht für einen Film steuert |
| `sensor.cinema_os_latest_movie` | Letzter Filmkauf, Attribut `anbieter` |

Leihfilme zählen nicht zur Sammlung.

## Profile und Sterne

Unter **Setup → Profile** legst du für jede Person ein Profil an. Heißt es wie das Home-Assistant-Konto, verbindet Cinema OS beides von selbst, sonst ordnest du das Konto dort zu. Für ein gemeinsames Tablet wählst du „Gemeinsames Gerät“ und wechselst mit dem Umschalter.

Persönlich sind Sterne, „Gesehen“, „Nicht für mich“, Kategorien und Startseite. Filme, Ausgaben, Reihen und Wiedergabe sind gemeinsam. Der Sensor für ungesehene Filme zählt für das erste Profil.

Profile trennen den Geschmack, sie sind kein Zugriffsschutz: Wer freigeschaltet ist, kann umschalten und auch die Sammlung und das Setup ändern.

## Was schauen wir heute?

Cinema OS schätzt aus deinen Sternen und Kategorien, wie dir ein Titel gefällt, über Genre, Regie, Besetzung, Reihe und TMDB-Schlagwörter. Alles läuft lokal. „Nicht für mich“ und in den letzten 90 Tagen gesehene Titel bleiben außen vor. Mit wenigen Bewertungen zählt vor allem die TMDB-Wertung.

## Sammlungscheck und Wunschliste

Der Sammlungscheck (über **Reihen** oder **Wunschliste**) vergleicht deine Filmreihen mit TMDB. Es zählen nur Teile mit gesichertem Erscheinungsdatum, Leihen gelten nicht als Besitz. Eigene Universen haben keine Soll-Liste und deshalb keine Quote.

Wünsche gelten für alle Profile. Preise vergleicht Cinema OS nicht, die Wunschliste verlinkt dafür zu JustWatch und Amazon.

## Cinema Mode

Startest du einen Film aus Cinema OS, begleitet die App ihn bis zum Ende. Unter **Setup → Wiedergabe** wählst du, welche Lampen im Film ausgehen und welche in der Pause leuchtet. Normales Fernsehen und Filme, die du direkt am Apple TV startest, lösen nichts aus.

- **Pause**, **Weiter** und **Beenden** in der Leiste steuern das Apple TV. „Beenden“ hält den Film an, geht zum Startbildschirm und stellt das Licht wieder her. Läuft inzwischen eine andere App, bleibt sie unberührt.
- Play und Pause per Fernbedienung meldet das Apple TV. Bei Discs meldet kein Gerät etwas, dafür gibt es Knöpfe in der Leiste. Sie steuern nur das Licht, den Player bedienst du selbst.
- Steuert eine eigene Automation dieselben Lampen, etwa bei Sonnenuntergang, ergänze dort die Bedingung, dass `binary_sensor.cinema_os_film_laeuft` nicht `on` ist. Cinema OS holt das Nachtlicht nach dem Film nach, wenn du dafür eine Helligkeit einträgst.

## Datensicherung

Die Datenbank liegt in `/data` und ist in jedem Home-Assistant-Backup enthalten. Postfach-Zugangsdaten sind davon ausgenommen. Unter **Setup** gibt es zusätzlich einen Export als JSON-Datei, der sich wieder einspielen lässt.

## Datenquelle

Filmdaten und Bilder stammen von TMDB. Dieses Produkt nutzt die TMDB-API, ist aber nicht von TMDB unterstützt oder zertifiziert.

## Mail-Import

Cinema OS liest deine Kaufbelege und trägt die Filme ein:

- **Apple** (Rechnungen von apple.com): Käufe und Leihfilme werden direkt übernommen.
- **Prime Video** (primevideo.com): Amazon nennt nicht, ob gekauft oder geliehen. Diese Filme landen in der Prüfliste.
- **Amazon-Bestellungen** (bestellbestaetigung@amazon.de): Blu-rays, 4K UHDs und DVDs werden erkannt, andere Artikel übersprungen.

### Empfohlen: Ordner exportieren und hochladen

So braucht Cinema OS keinen Zugang zu deinem Postfach:

1. Im Postfach einen Ordner anlegen, z. B. „Filmkäufe“ (bei Gmail ein Label).
2. Alle Kaufbelege von Apple, Prime Video und Amazon dorthin verschieben. Ein Filter kann das für neue Mails übernehmen.
3. Den Ordner als `.mbox` exportieren:
   - **Apple Mail (Mac):** Postfach → Postfach exportieren. In dem exportierten Paket liegt die Datei `mbox`, diese hochladen.
   - **Thunderbird:** mit dem Add-on „ImportExportTools NG“. Das geht mit jedem Anbieter, den Thunderbird abruft, z. B. web.de und GMX.
   - **Gmail:** Google Takeout, dort bei Gmail nur dieses Label auswählen. Das ZIP vorher entpacken.
4. Die Datei unter **Import → Belege hochladen** einlesen. Auf dem Handy im Browser, nicht in der Home-Assistant-App: Deren Dateiauswahl öffnet sich oft nicht.

Für neue Käufe den Ordner einfach wieder exportieren, bekannte Belege werden übersprungen. Einzelne Mails gehen auch als `.eml`. Alles außer Kaufbelegen wird sofort verworfen.

### Weitere Möglichkeiten

- **Einmalig abrufen:** Unter **Import** IMAP-Server, Benutzer und Passwort eingeben. Die Zugangsdaten bleiben nur während des Abrufs im Arbeitsspeicher.
- **Postfach dauerhaft einrichten:** Unter **Setup → Postfächer**, für regelmäßige Abrufe.

Server und Port nennt der Mailanbieter (z. B. `imap.web.de`, Port 993), der Ordner ist meist `INBOX`. Bei web.de und GMX muss der IMAP-Zugriff in den Postfach-Einstellungen eingeschaltet sein.

### Wie sicher ist das?

- Cinema OS öffnet den Ordner nur lesend. Es verändert, verschiebt oder markiert keine Mails.
- Gesucht wird nur nach Mails von Apple, Prime Video und Amazon-Bestellungen. Zuerst werden Absender, Betreff und Nachrichten-ID gelesen. Der Text von Apple-Mails wird nur geladen, wenn der Betreff nach einer Rechnung klingt.
- **Ein Mail-Passwort öffnet technisch trotzdem das ganze Postfach.** IMAP kennt keine Beschränkung auf bestimmte Absender. Verwende deshalb ein App-Passwort deines Anbieters. Auch das gibt meist das ganze Postfach frei, lässt sich aber einzeln widerrufen.
- Dauerhaft gespeicherte Zugangsdaten liegen unverschlüsselt im privaten Datenordner der App (`mailboxes.json`). **Backups enthalten sie nicht.** Nach einer Wiederherstellung zeigt Cinema OS an, welche Postfächer fehlen, und du trägst sie neu ein.
- Backups, die mit Version 1.2.0 oder älter erstellt wurden, enthalten die Zugangsdaten noch. Solche Backups löschen oder das Passwort beim Mailanbieter ändern.
- Rufst du Home Assistant über `http://` auf, geht das Passwort beim Eintippen unverschlüsselt durch dein Heimnetz.

### Eigenes Postfach nur für Belege

Für den Dauerbetrieb die sicherste Lösung, denn Cinema OS sieht dein Hauptpostfach dann gar nicht:

1. Ein zweites, kostenloses Postfach mit IMAP-Zugang anlegen, mit eigenem Passwort.
2. Im Hauptpostfach Filter anlegen, die Mails von `primevideo.com`, `email.apple.com` (Betreff „Rechnung“) sowie `bestellbestaetigung@amazon.de` und `auto-confirm@amazon.de` automatisch dorthin weiterleiten.
3. Nur das zweite Postfach in Cinema OS einrichten.

Wichtig: Der ursprüngliche Absender muss erhalten bleiben (oft „Umleiten“ genannt, bei Gmail-Filtern Standard). Bei einer Weiterleitung mit „WG:“ oder „Fwd:“ steht deine eigene Adresse als Absender da, solche Mails erkennt Cinema OS nicht. Ältere Belege einmalig per Datei oder einmaligem Abruf einlesen.

Ältere Versionen haben die Postfächer in der App-Konfiguration von Home Assistant gespeichert. Dort sind sie für Admins und Verwaltungswerkzeuge im Klartext lesbar. Cinema OS übernimmt sie beim ersten Start automatisch; danach die Einträge in der Konfiguration löschen.

### Zeitraum und Takt

`mail_since` legt fest, ab welchem Datum Belege gelesen werden. Mails werden standardmäßig nur abgerufen, wenn du in der Prüfliste auf „Abrufen“ klickst. Wer einen festen Takt möchte, trägt bei `mail_interval` den Abstand in Minuten ein (mindestens 10, `0` = nur auf Knopfdruck).

## Abspielen

„Abspielen“ auf der Filmseite startet den Film über Home Assistant: Das Apple TV wird eingeschaltet (Fernseher und
Receiver folgen per HDMI-CEC), danach öffnet Cinema OS den Film direkt in der Apple-TV-App oder in Prime Video.
Bei Prime wird die Profilauswahl auf Wunsch automatisch bestätigt. Für Discs schaltet Cinema OS den Receiver auf den
Disc-Eingang. Die Geräte wählst du unter Setup → Wiedergabe; ohne Auswahl schlägt Cinema OS passende Geräte vor.

## Discs erfassen

> **Hinweis:** In der Home-Assistant-App (Companion App) auf dem Handy funktionieren Dateiauswahl und Kamera oft nicht. Öffne Home Assistant zum Hochladen, Fotografieren und Scannen im Browser, z. B. in Safari oder Chrome. Cinema OS zeigt den Hinweis dort auch selbst an.

- **Barcode scannen:** Hinzufügen → Barcode scannen. Die Live-Kamera braucht HTTPS; ohne HTTPS geht „Foto vom Barcode“.
- **Regalfoto oder Liste:** Fotos werden über eine KI-Aufgabe (ai_task) in Home Assistant gelesen. Die Titel kannst du
  vor dem Import korrigieren. Dafür braucht die App Schreibzugriff auf den Medienordner (das Foto wird danach gelöscht).

## Serien

Serien erscheinen bei der Suche mit dem Zusatz „Serie“. Jede Version kann eine Staffel tragen (z. B. `2`, `1–3`
oder `komplett`). Serienkäufe aus Belegen werden automatisch zugeordnet.

## Wertungen (OMDb)

Mit einem kostenlosen Schlüssel von omdbapi.com (Option `omdb_key`) zeigt die Filmseite IMDb-, Rotten-Tomatoes- und
Metacritic-Wertungen. Sie werden beim Öffnen eines Films geholt und 30 Tage zwischengespeichert.

## Kategorien, Reihen und Universen

- **Kategorien** legst du unter Setup an und weist sie auf der Filmseite zu. Höchstens drei Kategorien erscheinen auf
  Home, alle stehen in der Seitenleiste.
- **Filmreihen** erkennt Cinema OS selbst über TMDB. Die Seite einer Reihe zeigt alle Teile in der richtigen Reihenfolge.
  Fehlende Teile sind blass dargestellt und lassen sich von dort hinzufügen.
- **Universen** legst du unter „Reihen“ oder auf einer Filmseite an. Du kannst einzelne Filme und Serien aufnehmen oder
  ganze Reihen übernehmen. Sortiert wird nach Jahr oder in deiner eigenen Reihenfolge.
- **Titelbild:** Auf der Seite einer Reihe gibt es unter „Bearbeiten“ einen Upload, im Hochformat 2 : 3
  (JPG, PNG oder WebP, höchstens 10 MB).
- In der Sammlung fasst der Schalter **„Reihen zusammenfassen“** Reihen und Universen zu je einer Kachel zusammen.
