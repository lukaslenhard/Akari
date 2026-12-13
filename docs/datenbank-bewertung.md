# Bewertung: Dokumentenorientierte Datenbank für Akari?

**Empfehlung: Nein, jetzt nicht.** Die Dateien bleiben Dateien, und der Zustand bleibt in JSON. Neu bewerten, wenn eine der Schwellen unten erreicht ist.

## Ausgangslage (Stand 11.12.2026, Live-Server)

| Größe | Wert |
|---|---|
| Konten | 1 |
| Dateien in der Ablage | 113 (310 MB) |
| Einträge in `.akari/state.json` | 111 |
| Platz auf der HDD | 752 GB frei von 916 GB |
| Gleichzeitige Nutzer | 1–2 |

Gespeichert wird heute so:
- **Dateien** (PDF, Office, Bilder) liegen als normale Dateien in der Ordnerstruktur `<Fach>/NN_Thema/…`, auf der HDD per Bind-Mount.
- **Zustand pro Ablage** (Art, Status, Notiz, Original) liegt in `.akari/state.json` und wird atomar geschrieben.
- **Konten, Einstellungen, Claude-Zugang** liegen in kleinen JSON-Dateien unter `AKARI_DATA`.
- **Backup**: nächtlich per Proxmox Backup Server, inklusive Bind-Mount über den eigenen Timer `akari-backup`.

## Was eine Dokumenten-Datenbank brächte – und was nicht

| Kriterium | Heute (Dateien + JSON) | Mit Dokumenten-DB (z. B. MongoDB, CouchDB, SQLite-JSON) |
|---|---|---|
| **Konsistenz** | Ein Prozess, ein Schreibweg (`jsonio.write_json` und `State.save` mit Sperre); das Review hat nur Race Conditions *zwischen* Prozessen gefunden (CLI neben dem Server), die selten sind | Transaktionen pro Dokument; löst Lost Updates zwischen Prozessen. Dateien und DB-Einträge können aber auseinanderlaufen (Datei verschoben, Eintrag nicht) – das Problem verschiebt sich nur |
| **Geschwindigkeit** | `state.json` mit 111 Einträgen hat ~20 KB, wird in Mikrosekunden gelesen. Der Dateibaum (`/api/tree`) ist durch das Durchlaufen der Ordner begrenzt, nicht durch JSON | Kein messbarer Gewinn bei dieser Größe. PDFs als Blobs in der DB wären sogar langsamer (kein Streaming per `FileResponse`, kein Seiten-Cache von PyMuPDF) |
| **Backup** | Dateien + JSON sind mit dem vorhandenen PBS-Backup vollständig und Datei für Datei wiederherstellbar | Braucht konsistente Dumps (oder Snapshots) zusätzlich zum Datei-Backup; einzelne Dateien wiederherzustellen wird umständlicher |
| **Komplexität** | Keine zusätzlichen Dienste; Ablage ist auch ohne Akari benutzbar (Dateimanager, Sync, USB) | Zusätzlicher Dienst oder Bibliothek, Migration, Schema-Pflege; die Ablage ist nicht mehr ohne Akari lesbar |
| **Umzugsaufwand** | – | Migration aller Zustände, Umbau von `library.py`, `organize.py`, `inbox.py`, `pipeline.py`, Tests und Backup; geschätzt 2–3 Tage |

Der wichtigste Punkt: **Die Ablage ist bewusst ein normaler Ordner.** Sie ist auch ohne Akari nutzbar (Dateimanager, Sync, USB), und der Ordner war schon vor Akari da (`akari umstellen`). Eine Datenbank würde diesen Vorteil aufgeben, ohne bei 100–1000 Dateien etwas zu beschleunigen.

## Was stattdessen hilft

Die realen Probleme aus dem Code-Review sind mit kleinen Mitteln gelöst bzw. lösbar:
- atomare, gesperrte JSON-Schreibwege (`akari/jsonio.py`, `State.save`),
- eine Sperre um das Vergeben von Nummern beim Ablegen,
- Journal vor dem Verschieben beim Neuordnen.

Falls später mehrere Prozesse (z. B. CLI und Server, oder mehrere Server-Worker) gleichzeitig schreiben sollen, wäre **SQLite** (eingebaut in Python, eine Datei, im Backup enthalten) der nächste Schritt – nur für den *Zustand*, nicht für die Dateien.

## Wann neu bewerten

- mehr als ~20 Konten oder ~20.000 Dateien pro Ablage,
- mehrere Server-Prozesse bzw. Rechner, die dieselbe Ablage schreiben,
- Volltextsuche über alle Dokumente gewünscht (dann eher ein Suchindex wie SQLite FTS5 neben den Dateien).
