# Teil 3: Performance

Regel: selbst messen und nur ändern, was messbar zu langsam ist. Als zu langsam gilt ein Server-Endpunkt mit mehr als **300 ms** oder mehr als **1 s**, bis im Browser die erste Seite des Viewers sichtbar ist.

Ergebnis: **Nichts liegt über der Schwelle.** Der langsamste Endpunkt braucht 34 ms (erste Seite eines 10-MB-Scans rendern, kalter Cache). Die erste Viewer-Seite ist im Browser nach höchstens 178 ms sichtbar. Deshalb gibt es keine Code-Änderung, nur das Messskript.

## Messung

`scripts/perf_messung.py --dir <arbeitsordner> [--runs 5] [--out messung.json] [--kein-browser]`

- **Test-Ablage:** Beim ersten Lauf legt das Skript im Arbeitsordner eine Ablage mit 148 Dateien an. Ihre Form folgt der echten Ablage auf dem Server: 113 Dateien ohne `.akari/`, 8 Fächer mit 2–7 Themen. Die Test-Ablage hat dieselben 8 Fächer (LF6–LF9, PuG, Deutsch, Ethik, Englisch) und 26 Themen. Sie enthält Arbeitsblätter mit 1–6 Seiten (Text, Schreiblinien, Tabellen), ausgefüllte Blätter mit Originalen in `Originale/`, Office-Dateien, Bilder, einen ausgenommenen Ordner und ein **Skript mit 40 Seiten**. Dazu kommen **drei eingescannte Handouts mit je ~10 MB** (Rauschbilder, nicht komprimierbar) und 6 Einträge mit Vorschlag im Drop-Fenster.
- **App:** Akari läuft wie in `tests/test_browser.py` mit uvicorn in einem Thread, ohne Überwachung. Claude ist blockiert, Konten und Daten liegen im Arbeitsordner.
- **kalt:** Server frisch gestartet, `State` neu geladen, Seitenbild-Cache (`.akari/cache`) geleert, erster Aufruf. Wert ist der Median über 7 Neustarts. Der Seiten-Cache des Betriebssystems bleibt dabei warm, denn ihn zu leeren bräuchte root.
- **warm:** derselbe Aufruf direkt danach, Median über 7 Wiederholungen.
- **Browser:** headless System-Chromium über Playwright. Gemessen wird die Zeit vom Klick auf die Datei in der Liste, bis das erste `#pages img` vollständig geladen ist (`complete && naturalWidth > 0`). „kalt“ heißt: neuer Browser-Kontext und leerer Server-Cache. „warm“ heißt: dieselbe Datei im selben Kontext noch einmal öffnen.
- **Rechner:** Entwicklungsrechner (16 Kerne, lokale SSD), Zugriff über 127.0.0.1, also ohne Netzwerk und ohne Cloudflare.

## Ergebnis

| Messpunkt | kalt (ms) | warm (ms) | Schwelle | über Schwelle? |
|---|---:|---:|---:|---|
| GET /login | 3 | 0 | 300 | nein |
| GET / | 1 | 1 | 300 | nein |
| GET /app.js | 1 | 1 | 300 | nein |
| GET /api/tree (148 Dateien) | 18 | 15 | 300 | nein |
| GET /api/jobs | 1 | 1 | 300 | nein |
| GET /api/neu (6 Einträge) | 5 | 2 | 300 | nein |
| GET /api/view, 1 Seite | 1 | 1 | 300 | nein |
| GET /render S. 1, 1 Seite | 13 | 1 | 300 | nein |
| GET /api/view, 40 Seiten | 2 | 2 | 300 | nein |
| GET /render S. 1, 40 Seiten | 13 | 1 | 300 | nein |
| GET /api/view, 10-MB-Scan | 1 | 1 | 300 | nein |
| GET /render S. 1, 10-MB-Scan | 34 | 2 | 300 | nein |
| GET /files, 10-MB-Scan (Download) | 9 | 9 | 300 | nein |
| Browser: 40-Seiten-PDF öffnen → S. 1 sichtbar | 111 | 62 | 1000 | nein |
| Browser: 10-MB-Scan öffnen → S. 1 sichtbar | 178 | 61 | 1000 | nein |

Vorher und nachher sind gleich, weil nichts geändert wurde.

## Geprüfte Verdachtsfälle

- **`/api/tree` liest bei jeder Anfrage Platte und state.json neu ein:** Der Baum wird zwar jedes Mal neu gescannt, aber `State` ist pro Ablage und Prozess zwischengespeichert. Die Datei `state.json` wird also nur einmal gelesen. Bei 148 Dateien dauert der Aufruf 15–18 ms.
- **Viewer rendert alle Seiten vorab:** Nein. `/api/view` liest nur die Seitengrößen (2 ms bei 40 Seiten). Die Bilder haben `loading="lazy"`, darum lädt der Browser nur die sichtbaren Seiten.
- **Fehlendes Caching der Seitenbilder:** Gerenderte PNGs landen in `.akari/cache`; nach dem ersten Mal dauert ein Aufruf 1–2 ms. Außerdem sendet der Server `Cache-Control: max-age=3600`. Ein warmes Öffnen im Browser ist deshalb im Wesentlichen nur noch Klick und Layout (~60 ms).
- **Synchrones Rendern blockiert die Event-Loop:** `/render` und `/api/view` sind normale `def`-Endpunkte und laufen in FastAPIs Threadpool, nicht in der Event-Loop.

## Einordnung

Der Homeserver (LXC auf Proxmox) ist langsamer als der Entwicklungsrechner, und über das Netz kommen Latenz und Übertragungszeit dazu. Der Abstand zur Schwelle ist aber groß: Der langsamste Endpunkt bleibt etwa um den Faktor 9 unter der Schwelle, der Browser etwa um den Faktor 5,6. Sollte es auf dem Server trotzdem langsam wirken, sollte man dort zuerst mit demselben Skript messen, bevor man Code ändert.
