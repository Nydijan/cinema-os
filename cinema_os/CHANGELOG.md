# Changelog

## 1.2.4

- Cinema Mode: „Beenden“ hält den Film auf dem Apple TV jetzt wirklich an und geht zum Startbildschirm. Vorher endete nur die Lichtsteuerung.
- Neue Knöpfe „Pause“ und „Weiter“ in der Leiste. Vor dem Filmstart heißt der Knopf „Abbrechen“, bei Discs „Fertig“.

## 1.2.3

- Startseite: alle Kennzahlen in einer Leiste aus gleich großen Kacheln. Disc-Formate stehen jetzt neben Apple TV und Prime Video.
- „in 4K“ ist klickbar und öffnet die passenden Titel. In der Sammlung gibt es dafür den Filter „Nur 4K“.
- „Filme“ öffnet jetzt nur Filme, passend zur angezeigten Zahl.

## 1.2.2

- Hinweis für die Home-Assistant-App (Companion App) überall, wo Dateien oder Kamera gebraucht werden: Import, Regalfoto, Barcode-Scan, eigenes Titelbild und Datensicherung. Mit Knopf „Im Browser öffnen“.
- Der Barcode-Scan verweist in der Home-Assistant-App nicht mehr auf „Foto vom Barcode“.

## 1.2.1

- Postfach-Zugangsdaten sind nicht mehr Teil der Home-Assistant-Backups. Nach einer Wiederherstellung zeigt Cinema OS an, welche Postfächer neu eingetragen werden müssen.
- Ältere Backups enthalten die Zugangsdaten noch: löschen oder das Passwort beim Mailanbieter ändern.

## 1.2.0

- Mail-Import: Belege lassen sich einmalig abrufen, ohne dass das Passwort gespeichert wird.
- Neuer empfohlener Weg ganz ohne Postfach-Zugang: Mailordner mit den Kaufbelegen als .mbox exportieren und hochladen, mit Anleitung auf der Import-Seite.
- Bei Apple-Mails wird der Text nur noch geladen, wenn der Betreff nach einer Rechnung klingt.
- Sicherheitshinweise am Formular, Anleitung für ein eigenes Beleg-Postfach in der Dokumentation.
- Die Import-Seite verweist für Postfächer nicht mehr auf die Home-Assistant-Konfiguration.

## 1.1.0
- Sammlungswert auf der Startseite: Kaufpreise plus Schätzwerte für Versionen ohne Preis (eigenes Feld, `POST /api/schaetzpreise`)
- Quellen-Zeile mit UHD Blu-ray, Blu-ray, DVD und VHS
- „x-mal gesehen“: automatisch ab 80 % Laufzeit im Cinema Mode, per + und − auf der Filmseite

## 1.0.6

- Preis-Nachtrag prüft die Daten per Prüfsumme auf Übertragungsfehler.

## 1.0.5

- Preise, Kaufdaten und Bestellnummern lassen sich gesammelt nachtragen, zum Beispiel aus dem Amazon-Datenexport. Es werden nur leere Felder gefüllt.
- Mail-Import: Ein Prime-Beleg, dessen Bestellnummer schon beim Film steht, legt keine zweite Version mehr an.

## 1.0.4

- Versionsanzeige in der Oberfläche korrigiert.

## 1.0.3

- Mail-Import: Das neue Format der Prime-Video-Bestellmails wird erkannt. Schon gelesene Mails ohne Treffer werden einmal neu gelesen.
- Ein Prime-Beleg ergänzt Preis und Kaufdatum bei einer schon erfassten Version, statt sie zu doppeln. Einzelfolgen zählen zur Staffel.

## 1.0.2

- Serien: Das Feld „Staffel“ wird beim Bearbeiten und beim Hinzufügen einer Version jetzt gespeichert.

## 1.0.1

- Cinema Mode: Lampen einzeln per Auswahlliste mit „+ Lampe hinzufügen“ statt einer langen Liste zum Ankreuzen.

## 1.0.0

- Cinema Mode: Nach „Abspielen“ zeigt eine Leiste, was passiert: Start, Film läuft, Pause, Ende oder Fehler. „Beenden“ bricht auch einen laufenden Start ab.
- Licht: Gewählte Lampen gehen beim Film aus, in der Pause geht ein Pausenlicht an, am Ende ist alles wie vorher. Von Hand geschaltete Lampen bleiben unberührt. Einstellbar unter Setup → Wiedergabe.
- Am Filmende fragt Cinema OS, ob der Titel als gesehen gilt.
- Neuer Sensor `binary_sensor.cinema_os_film_laeuft` als Bedingung für eigene Automationen.
- Discs: Bei Denon-Receivern wählt Cinema OS den Eintrag, der auch einschalten kann.
- Neue Quelle: VHS.

## 0.9.1

- Schnellbewertung: Nach dem Tippen bleiben die erfassten Sterne kurz stehen, bevor der nächste Titel kommt. Oben steht die letzte Bewertung mit „Ändern“.

## 0.9.0

- Sammlungscheck: Filmreihen, denen nur ein Teil fehlt, weitere Lücken, angekündigte Teile und Lieblinge in DVD-Qualität. „Kein Interesse“ und „Reihe ausblenden“ räumen auf, alles lässt sich zurückholen.
- Wunschliste mit Wunschformat. Ein passender Kauf hakt den Wunsch von selbst ab, ein HD-Kauf erfüllt keinen 4K-Wunsch.
- Dublettenwarnung beim Hinzufügen und Scannen, wenn dieselbe Fassung schon da ist. Ein zweites Exemplar bleibt möglich. Der Sammlungscheck zeigt vorhandene Dubletten.
- Die Suche zeigt, welche Ausgaben du schon hast.
- Sicherung (JSON-Export) enthält Wünsche und Ausgeblendetes.

## 0.8.1

- Vorschläge: Schätzung an echten Bewertungen nachjustiert, sehr ähnliche Titel zählen stärker. „Zum Nachdenken“ und „Heist“ kennen mehr Schlagwörter.

## 0.8.0

- „Was schauen wir heute?“: drei Vorschläge aus der eigenen Sammlung, passend zu Sternen und Kategorien der Person. Bei „Beide“ zählt vor allem, wer den Titel weniger mögen dürfte. Jeder Vorschlag nennt den Grund und die Ausgabe, die gestartet wird.
- Wünsche: Stimmung oder eigene Kategorie, Laufzeit, gesehen oder nicht, 4K, Streaming oder Disc. Passt nichts, zeigt die Seite, welcher Wunsch im Weg steht.
- Dafür lädt Cinema OS im Hintergrund die TMDB-Schlagwörter aller Titel. Gerechnet wird nur lokal.

## 0.7.0

- Profile: Sterne, „Gesehen“, Kategorien und Startseite gehören jetzt je einer Person. Das Home-Assistant-Konto wählt das Profil, der Umschalter wechselt zu einer anderen Person oder zu „Beide“. Bisherige Kategorien und Häkchen gehen an das erste Profil.
- Sterne: 1 bis 5 in halben Schritten, direkt beim Film. „Nicht für mich“ für alles, was nie infrage kommt.
- Schnellbewertung: Titel nacheinander bewerten oder überspringen, der letzte Schritt lässt sich zurücknehmen.
- „Gesehen“ mit Datum, neu sortieren nach „Eigene Sterne“ und „Lange nicht gesehen“, filtern nach gesehen, Sternen und unbewertet.
- Cinema OS erscheint auch bei Konten ohne Administratorrechte in der Seitenleiste. Konten ohne Profil sehen die Sammlung erst nach Freigabe unter Setup → Profile.
- Sicherung (JSON-Export) enthält Profile und Sterne. Ältere Sicherungen lassen sich weiter einspielen.

## 0.6.9

- Sicherung (JSON-Export) vollständig einspielen: Mehrere Ausgaben derselben Quelle, Staffeln, „Gesehen“, Wertungen und das Hinzugefügt-Datum gehen nicht mehr verloren. Erneutes Einspielen erzeugt weiterhin keine Dubletten.
- Reihen: Geliehene Filme zählen nicht mehr als Besitz und tragen das Abzeichen „geliehen“. „Fehlt“ und „angekündigt“ werden getrennt gezählt.

## 0.6.8

- Erfassungs-Schnittstelle: HDR und Ton werden mit übernommen. Bei schon vorhandener Version werden nur leere Angaben ergänzt, nichts überschrieben.

## 0.6.7

- Interne Erfassungs-Schnittstelle nimmt auch Streaming-Käufe (Apple TV, Prime Video) mit Abspiel-Link und Bildqualität an.
- Dokumentation: Kategorien, Reihen und Universen beschrieben.

## 0.6.6

- „Sammlung“ im Menü zeigt immer die ganze Sammlung, auch wenn vorher eine Kategorie geöffnet war (andere Filter und Sortierung bleiben erhalten).

## 0.6.5

- Universen: mehrere Titel auf einmal hinzufügen (Häkchen, „Alle auswählen“).
- Die Suche im Universum findet Filme und Serien gleichermaßen, auch über Originaltitel und Inhaltsangabe (z. B. Crusade bei „Babylon“). Jeder Treffer zeigt, ob Film oder Serie.

## 0.6.4

- Reihen: Cinema OS erkennt Filmreihen über TMDB selbst. Eine Reihen-Seite zeigt alle Teile in der richtigen Reihenfolge, fehlende blass mit „+ Hinzufügen“, angekündigte extra markiert.
- Eigene Universen (z. B. Marvel): selbst anlegen, Filme einzeln oder ganze Filmreihen übernehmen, nach Jahr oder eigener Reihenfolge sortieren.
- Eigenes Titelbild je Reihe oder Universum hochladen (JPG, PNG, WebP, bis 10 MB).
- Sammlung: Schalter „Reihen zusammenfassen“ (bleibt gespeichert), eine Kachel je Reihe ab zwei Titeln.
- Filmseite: Link zur Filmreihe und Universen per Klick zuordnen. Neuer Menüpunkt „Reihen“.
- Sicherung enthält jetzt auch die eigenen Universen.

## 0.6.3

- Kategorien in der Seitenleiste unter Home (mit Anzahl), Klick öffnet die Sammlung mit dieser Kategorie.
- Home neu: drei Spalten aus je zwei Kacheln (Filme/Serien, 4K/ungesehen, Apple TV/Prime Video) und darunter je einer Kategorie mit 6 Filmen (3 × 2, zufällig gewählt). Am Handy erst die Kacheln, dann die Kategorien.
- Höchstens 3 Kategorien auf Home.

## 0.6.2

- Interne Schnittstelle zum Erfassen (nur über Home Assistant): Suche, Abgleich mit der Sammlung und Anlegen von Disc-Versionen. Fügt nur hinzu, überspringt Doppeltes, löscht nichts.

## 0.6.1

- Regalfoto: „Kamera öffnen“ nimmt Fotos direkt in Cinema OS auf (funktioniert auch in der Home-Assistant-App, die keine Dateiauswahl öffnet).
- In der Home-Assistant-App: Hinweis und Knopf „In Safari öffnen“ bei Uploads.

## 0.6.0

- Neu: Serien. Suche, Hinzufügen und Neu-Zuordnen finden Filme und Serien (auch Miniserien wie „Dune – Der Wüstenplanet“). Versionen haben eine Staffel (z. B. 2, 1–3, komplett).
- Serienkäufe aus Apple-, Prime- und Amazon-Belegen werden jetzt übernommen; die Staffel wird aus dem Titel gelesen.
- Sammlung: Filter „Nur Filme / Nur Serien“, Serien-Kennzeichnung am Poster, eigene Kachel „Serien“ auf Home.
- Neu: Wertungen von IMDb, Rotten Tomatoes und Metacritic über OMDb (kostenloser Schlüssel in der App-Konfiguration). Sortierung nach IMDb-Wertung.
- Datenbank: Filme und Serien mit gleicher TMDB-ID können nebeneinander stehen (Umstellung beim ersten Start, automatisch).

## 0.5.2

- Setup am Handy: Kategorien-Zeilen sauber zweizeilig (Beschriftungen überlappten), Dateifeld der Datensicherung bleibt im Rahmen.

## 0.5.1

- Abspielen findet Links jetzt auch für Filme ohne Beleg: über JustWatch (Treffer per TMDB-ID, Apple TV und Prime Video), den Apple-Katalog und die iTunes-Suche. Gefundene Links werden gespeichert.
- Setup → Wiedergabe: „Link-Suche testen“ zeigt, welche Quelle einen Film findet.
- Notlösung: Feld „Abspiel-Link“ unter „Bearbeiten“ (geteilte Apple-TV- oder Prime-Links werden umgewandelt).

## 0.5.0

- Neu: Abspielen. Startet den Film über Home Assistant auf dem Apple TV (Fernseher und Receiver per HDMI-CEC), in der Apple-TV-App oder Prime Video; bestätigt die Prime-Profilauswahl. Bei Discs wird der Receiver umgeschaltet. Geräte unter Setup → Wiedergabe.
- Apple-Links werden aus der Store-ID des Belegs ermittelt (sonst über die iTunes-Suche) und gemerkt.
- Neu: Barcode scannen (Kamera, Foto oder Eintippen). Nachschlagen über UPCitemdb, optional EAN-Search. Bereits erfasste Barcodes werden erkannt, Boxen lassen sich direkt aufteilen.
- Neu: Regalfoto oder Titelliste. Fotos werden über die KI-Aufgabe in Home Assistant gelesen; die Titel laufen durch Abgleich und Prüfliste, ohne doppelte Disc-Versionen.
## 0.4.4

- Postfächer werden jetzt in der App unter **Setup → Postfächer** verwaltet. Die Zugangsdaten liegen nur im privaten Datenordner der App und werden nach dem Speichern nie wieder angezeigt. In der Home-Assistant-Konfiguration waren sie für Admins und Verwaltungswerkzeuge im Klartext lesbar.
- Vorhandene Postfächer aus der Konfiguration werden beim ersten Start übernommen. Ein Hinweis erinnert daran, sie danach in der Konfiguration zu löschen.
- Mails werden standardmäßig nur noch auf Knopfdruck abgerufen. Ein fester Takt lässt sich mit `mail_interval` (Minuten) weiter einstellen.

## 0.4.3

Sicherheitsupdate aus einem Audit. Bitte zeitnah installieren.

- Filmtitel und Kategorienamen können im Lösch-Dialog keinen Code mehr ausführen.
- Mailabruf prüft das Zertifikat des Mailservers. Belege zählen nur noch von den echten Absenderdomains von Apple, Amazon und Prime Video; Mails mit fehlgeschlagenem DMARC werden ignoriert.
- Die App ist nur noch über Home Assistant (Ingress) erreichbar, nicht mehr direkt von anderen Add-ons. Formulare von fremden Webseiten werden abgelehnt.
- Präparierte Mails können die App nicht mehr lahmlegen; eine unlesbare Mail blockiert den Abruf nicht mehr und wird in der Oberfläche gemeldet.
- Bilder aus Belegen nur noch von Apples Bildserver; Bildpfade und Kategoriefarben werden geprüft.
- Pakete aktualisiert: FastAPI 0.168.3 (Starlette 1.11.2), python-multipart 0.0.37.
- Kleinere Korrekturen: Versionen nur am eigenen Film löschbar, übernommene Belege nicht mehr verwerfbar, Disc-Dubletten werden erkannt, Größengrenzen für Uploads und Sicherungen.

## 0.4.2

- Detailseite: eigener „Zurück“-Knopf oben links (für die Home-Assistant-App auf iOS ohne Zurück-Geste). Führt an die Stelle zurück, von der du kamst.

## 0.4.1

- Sammlung merkt sich Filter, Sortierung und Scrollposition. Über „Sammlung“ oder die Zurück-Taste kommst du an dieselbe Stelle zurück.

## 0.4.0

- Neu: Boxsets in Einzelfilme aufteilen. Die App findet die Filmreihe auf TMDB, du hakst die Filme ab; jeder bekommt eine eigene Version mit Kaufdatum, anteiligem Preis und den Kategorien der Box.
- Boxen (Trilogie, 3er Box, Collection, 1-5 …) werden beim Import erkannt und nicht mehr als Einzelfilm geraten. In der Prüfliste: „Box übernehmen & aufteilen“.

## 0.3.3

- Kachel „zu prüfen“ auf Home führt zur Prüfliste.

## 0.3.2

- Home: Ein Klick auf ein Poster zeigt den Film zuerst oben im Kopfbereich (mit Trailer-Knopf). Ein zweiter Klick oder „Zum Film“ öffnet die Detailseite.

## 0.3.1

- Neu: „Film auf TMDB suchen“ bzw. „Neu zuordnen“ auf jeder Filmseite. Versionen, Kategorien und „gesehen“ bleiben erhalten; doppelte Einträge werden zusammengeführt.
- Zusätze wie „(Extended Cut)“ oder „(Final Cut)“ stören die Suche nicht mehr und landen als Fassung in der Version.
- Sammelaktionen übernehmen keine Positionen ohne Treffer mehr.
- Deutsche Beschriftungen für die Postfach-Felder.

## 0.3.0

- Neu: Import aus dem Postfach (IMAP). Liest Kaufbelege von Apple, Prime Video und Amazon-Bestellungen.
- Discs aus Amazon-Bestellungen (Blu-ray, 4K UHD, DVD, Steelbook) werden erkannt, andere Artikel ignoriert.
- Eindeutige Käufe landen direkt in der Sammlung, alles andere in der neuen Prüfliste (Import).
- Prüfliste mit Sammelaktionen: als Kauf oder Leihe übernehmen, neu abgleichen, ignorieren, anderen Film wählen.
- .eml-Dateien lassen sich auch direkt hochladen.
- Benachrichtigung in Home Assistant bei neuen Käufen.
- Neue Sensoren: letzte Synchronisierung und Synchronisierungsfehler.

## 0.2.0

- Eigene Kategorien (Start: „Alltime Favorite“, „Guilty Pleasure“), in Setup anlegen, umbenennen, färben, löschen
- Kategorien am Film per Klick zuordnen, in der Sammlung filtern
- Startseite zeigt Galerien der Kategorien mit „Home“, z. B. Lieblingsfilme
- Export und Import enthalten Kategorien, Import legt manuelle Filme nicht doppelt an

## 0.1.2

- Versionen bearbeiten (Preis, Bild, HDR, Ton, Datum, Notiz)
- Trailer: YouTube-Fehler 153 behoben, zusätzlich Link zu YouTube

## 0.1.1

- MQTT-Sensoren: Supervisor-Zugang auch aus der s6-Umgebung lesen, Verbindung protokollieren
- Build-Angaben aus build.yaml ins Dockerfile verschoben

## 0.1.0

- Erste Version: Sammlung mit Suche, Filter und Sortierung
- Filme per TMDB-Suche oder von Hand anlegen, mehrere Versionen pro Film
- Kauf, Leihe und „offen“ unterscheiden, Leihen zählen nicht zur Sammlung
- Sensoren über MQTT Discovery
- JSON-Export und -Import
