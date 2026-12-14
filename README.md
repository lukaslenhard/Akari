# Akari 灯

Schulablage für Berufsschüler aus dem Hotaru-Universum. Akari (灯, „Licht") sortiert Unterrichtsdateien nach **Fach und Thema** und füllt **Arbeitsblätter mit Claude aus**: Die Antworten erscheinen blau auf dem Original und lassen sich ein- und ausblenden. Mehrere Schüler können sich anmelden, jede Person hat ihre eigene Ablage.

- [Schnellstart](#schnellstart)
- [Ablage](#ablage)
- [Oberfläche](#oberfläche)
- [Ausfüllen mit Claude](#ausfüllen-mit-claude)
- [Konten](#konten)
- [Betrieb auf einem Server](#betrieb-auf-einem-server)
- [Befehle](#befehle)
- [Umgebungsvariablen](#umgebungsvariablen)
- [Aufbau des Codes](#aufbau-des-codes)
- [Entwicklung](#entwicklung)

## Schnellstart

Voraussetzungen: Python ≥ 3.11, LibreOffice (nur zum Umwandeln von Word-/ODF-Dateien), DejaVu-Schriften und entweder [Claude Code](https://claude.com/claude-code) (Abo) oder ein Anthropic-API-Key.

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/akari app            # Oberfläche im Browser + Ordner-Überwachung
```

Beim ersten Start unter http://localhost:8765/setup das erste Konto anlegen. Es wird Admin und bekommt die vorhandene Ablage (`AKARI_ROOT`, Standard `~/Dokumente/Berufsschule`).

Als Benutzerdienst: `contrib/akari.service` nach `~/.config/systemd/user/` kopieren, den Pfad in `ExecStart` anpassen, dann `systemctl --user daemon-reload && systemctl --user enable --now akari`.

## Ablage

```
<Fach>/NN_Thema/NN_Titel_ausgefuellt.pdf     ← ausgefülltes Arbeitsblatt
<Fach>/NN_Thema/NN_Titel.pdf                 ← Skript, Material, offenes Blatt …
<Fach>/Originale/NN_Thema/NN_Titel.pdf       ← leeres Original eines ausgefüllten Blatts
Eingang/                                     ← hier abgelegte Dateien werden automatisch einsortiert (nur mit Überwachung)
.akari/                                      ← Zustand, Einstellungen, Journal
```

- Ein Fach ist nur in **Themen** (Unterrichtseinheiten) unterteilt. Die **Art** jeder Datei (Arbeitsblatt, Skript, Material) und das **Lehrjahr** eines Themas stehen in `.akari/state.json` und erscheinen in der Oberfläche als Markierung.
- Namen folgen einem festen Schema: fortlaufend `NN_`, Wörter mit `_` verbunden, ohne Sonderzeichen, Lehrerkürzel oder Versionsangaben.
- Ordner, die kein Fach sind, stehen in `.akari/ablage.json` unter `ausgenommen`. Akari fasst sie nie an.
- Jede Verschiebung beim Neuordnen wird in `.akari/journal/` festgehalten und lässt sich rückgängig machen.

## Oberfläche

Oben gibt es vier Reiter: **Start**, **Ablage**, **Aufgaben** und **Noten**.

- **Start**: Übersicht mit anstehenden Aufgaben (Schnellerfassung per Enter), Notenschnitt je Fach, offenen Arbeitsblättern, zuletzt abgelegten Dateien und laufenden Aufträgen.
- **Aufgaben**: Aufgaben mit Fälligkeit (Datum, optional Uhrzeit), Fach, Notiz und verknüpfter Datei, gruppiert nach überfällig, heute, morgen, diese Woche, später und ohne Datum. Im Viewer legt **＋ Aufgabe** eine Aufgabe zur geöffneten Datei an. Der Reiter zeigt, wie viele Aufgaben heute fällig oder überfällig sind.
- **Noten**: Noten von 1 bis 6, auch mit Tendenz (`2+` = 1,7, `2-` = 2,3) oder Komma (`2,5`). Jede Note hat eine Art mit Gewicht (Standard: Schulaufgabe ×2, sonst ×1); Arten und Gewichte sind einstellbar. Schnitt je Fach = Σ Gewicht × Note ÷ Σ Gewicht, der Gesamtschnitt ist das Mittel der Fach-Schnitte.
- **Fächer verwalten** (⚙ neben „Fächer“ oder im Menü): Kurzname (= Ordner), voller Name, Farbe und Reihenfolge. Claude ordnet neue Dateien **nur** in diese Fächer ein. Umbenennen verschiebt den Ordner samt Originalen, Noten und Aufgaben. **⇄ Neu einordnen** lässt Claude die Dateien eines Fachs prüfen und falsch einsortierte verschieben; **Auflösen** verteilt alle Dateien auf die übrigen Fächer und entfernt das Fach.
- **Präsentationen**:
  - **◧ Präsentation** im Themenkopf: Claude erstellt aus dem Material des Themas eine PPTX mit Sprechernotizen (Thema, Folienzahl, Dauer und Vorgaben einstellbar).
  - **▶ Präsentieren** im Viewer: Vollbild, Folie für Folie (Pfeiltasten, Leertaste, Klick; Esc beendet). Geht mit PPTX, ODP und PDF.
  - **🎤 Vortrag** im Viewer einer Präsentation: Claude erstellt ein PDF mit Einstieg, Stichpunkten und Sprechtext je Folie, Zeitplan, möglichen Rückfragen samt Antworten und Tipps.

- **＋ Dateien / Drag & Drop**: Dateien ins Fenster ziehen. Claude schlägt **Fach, Thema, Art und Titel** vor, und Akari zeigt das Ziel an, z. B. `ITS › 06 IPv4 und Subnetting › 05_Subnetting_Übung.pdf`. Alles lässt sich ändern, auch ein neues Fach oder ein neues Thema mit Lehrjahr anlegen. Danach **Einordnen** oder **Ausfüllen** (einordnen und Lösungen eintragen lassen).
  - ZIPs werden entpackt und Ordner für Ordner einsortiert.
  - Große Dateien werden in 32-MB-Stücken hochgeladen und passen so durch Proxys mit Größenlimit (z. B. 100 MB bei Cloudflare).
- **Fach → Themen**: jede Datei mit Art und Status. **Ausfüllen** füllt offene Arbeitsblätter aus, **✎** ändert Fach, Thema, Art oder Titel. Die Originale werden mitverschoben.
- **Viewer**: Seiten direkt im Browser, auch Word- und LibreOffice-Dateien. Bei ausgefüllten Blättern blendet der Schalter **Lösungen** die Antworten aus und zeigt das leere Original.
- **Menü oben rechts**: Konten, Passwort ändern, Claude verbinden und Ausfüll-Weg wählen (die letzten beiden nur für Admins).
- **Design**: Farben und Logo kommen live aus Hotaru (`~/.cache/hotaru/palette.json`, `~/.config/hotaru/templates/logo.svg`). Ändert `hotaru-theme` die Palette, übernimmt Akari sie innerhalb von 30 s.

## Ausfüllen mit Claude

| Weg | Wie | Kosten |
|---|---|---|
| **abo** | Claude Code headless (`claude -p`) | keine Zusatzkosten, zählt gegen die Grenzen des Abos |
| **api** | Anthropic SDK | nach Verbrauch, grob 0,20–0,50 $ pro Blatt |
| **auto** (Standard) | zuerst Abo, bei Problemen die API | – |

Umschalten: in der Oberfläche (nur Admins) oder mit `akari backend abo|api|auto`. Die Einstellung gilt für alle Konten.

**Claude verbinden** geht direkt in der Weboberfläche, auch ohne Shell auf dem Server:
- *Abo*: Akari startet `claude setup-token`, zeigt den Anmeldelink, und man fügt den Code von claude.ai ein. Das Token gilt ein Jahr.
- *API*: API-Key einfügen. Alternativ werden `ANTHROPIC_API_KEY` oder eine `ant auth login`-Anmeldung genutzt.

Beides liegt in `AKARI_DATA/claude.json`, ist nur für den Dienstbenutzer lesbar und wird nie an den Browser zurückgegeben.

Ablauf pro Blatt (`akari/claude_fill.py`):
1. Seitenbilder mit Raster und eine genaue Layoutliste gehen an Claude.
2. Claude liefert die Einträge als Structured Output.
3. Akari legt die Einträge blau über das Original (`*_ausgefuellt.pdf`), das leere Original wandert nach `Originale/`.
4. Eine Prüfrunde (mittlerer Effort, ohne den Plan-Kontext): Claude sieht nur die gerenderten Seiten mit Einträgen und meldet Korrekturen für einzelne Einträge.

### Löschen

🗑 auf jeder Kachel/Zeile oder „Löschen“ im Viewer legt den Eintrag in den Papierkorb `.akari/papierkorb/` – bei ausgefüllten Arbeitsblättern zusammen mit dem leeren Original. Direkt danach bietet Akari „Rückgängig“ an; sonst liegen die Dateien im Papierkorb unter ihrem alten Pfad. Ganze Fächer lassen sich so nicht löschen.

### Zusammenfassungen

- **✦ Zusammenfassen** im Kopf jedes Themas: Claude liest alle Dateien des Themas (bei Arbeitsblättern die ausgefüllte Version mit Lösungen) und erstellt ein Lern-PDF mit Überblick, Kernaussagen, Fachbegriffen, Merksätzen und Übungsfragen. Es liegt als Skript im Thema (`NN_Zusammenfassung.pdf`).
- **✦ Fach zusammenfassen** neben dem Fachnamen: Gesamtzusammenfassung aus den Themen-Zusammenfassungen (bzw. den Dateien, wo es noch keine gibt), abgelegt in `00_Zusammenfassung/`.
- Läuft im Hintergrund unter „Aufträge“, über dasselbe Backend wie das Ausfüllen (Abo oder API). Neu erstellen sichert die alte Version in `.akari/backup/`. Nur lesbarer Text geht an Claude – reine Scans werden übersprungen.

### Wenn das Internet abbricht

- Das Original bleibt immer unverändert; das ausgefüllte PDF entsteht erst in einem temporären Ordner und wird nur bei Erfolg abgelegt.
- Bricht die Verbindung **während einer Prüfrunde** ab, sind die Antworten schon fertig: Akari speichert das Blatt trotzdem, mit dem Hinweis „⚠ Nicht geprüft“. Bei Bedarf „Neu ausfüllen“.
- Bei **Verbindungsfehlern, Serverüberlastung oder Rate-Limit** steht die Datei auf „Fehler – neuer Versuch um HH:MM“ und wird automatisch erneut versucht (nach 2, 5, 10, 20, 30, 60 Minuten; `AKARI_RETRY_MINUTES`). Andere Fehler (Anmeldung, Abo-Grenze, abgelehnte Anfrage) werden nicht automatisch wiederholt.
- Geplante Neuversuche überleben keinen Neustart des Dienstes; dann „Ausfüllen“ klicken oder `akari scan`.

## Konten

- Das erste Konto (über `/setup`) wird Admin und bekommt die Ablage `AKARI_ROOT`. Weitere Konten bekommen eine eigene leere Ablage unter `AKARI_ABLAGEN/<name>`.
- Konten liegen in `AKARI_DATA/users.json`, Passwörter nur als scrypt-Hash. Sitzungen sind signierte Cookies (`AKARI_DATA/secret.key`) und werden ungültig, sobald sich das Passwort ändert.
- Fehlgeschlagene Anmeldungen werden pro IP und Konto gebremst.
- ⚠️ Alle Konten füllen über den Claude-Zugang dieser Installation aus.

## Betrieb auf einem Server

`akari serve` ist die Variante für das Netzwerk: Anmeldung mit Konten, standardmäßig ohne Ordner-Überwachung.

```bash
akari serve --host 0.0.0.0 --port 8765          # --watch: zusätzlich Eingang/ überwachen
```

Beispiel für einen Systemdienst (`/etc/systemd/system/akari.service`) mit eigenem Benutzer `akari`:

```ini
[Service]
User=akari
Environment=AKARI_ROOT=/srv/akari/ablagen/<admin>
Environment=AKARI_ABLAGEN=/srv/akari/ablagen
Environment=TMPDIR=/srv/akari/tmp
Environment=PATH=/home/akari/.local/bin:/usr/local/bin:/usr/bin:/bin
EnvironmentFile=-/etc/akari.env
ExecStart=/home/akari/akari/.venv/bin/akari serve --host 0.0.0.0 --port 8765
Restart=on-failure
```

- **Hinter einem Reverse-Proxy oder Cloudflare Tunnel**: Akari setzt das Sitzungscookie als `Secure`, sobald die Anfrage per HTTPS kommt, und nimmt für die Login-Bremse die echte Client-IP aus `CF-Connecting-IP`.
- **`TMPDIR`** sollte auf derselben Platte wie die Ablagen liegen, weil Uploads und entpackte ZIPs dort zwischengespeichert werden.
- **Backup**: die Ablagen *und* `AKARI_DATA` (Konten, Sitzungsschlüssel, Claude-Zugang) sichern.
- **Update**: `git pull` im Repo, dann `systemctl restart akari`. Nicht neu starten, während in der Oberfläche gerade eine Claude-Anmeldung (`setup-token`) läuft, sonst bricht sie ab.

## Befehle

```
akari app [--port P] [--no-browser]       lokale App: Oberfläche + Ordner-Überwachung
akari serve [--host H] [--port P] [--watch]   Web-App mit Konten
akari watch                               nur Ordner-Überwachung
akari fill DATEI… [--force]               bestimmte Dateien ausfüllen
akari scan [--all] [--dry]                alle neuen Dateien ausfüllen
akari status [-v]                         Übersicht
akari backend [auto|abo|api]              Ausfüll-Weg anzeigen oder setzen
akari ordnen [FACH…] [--apply [--neu]] [--undo [letzte|alle]]
                                          Fach von Claude neu in Themen ordnen lassen
akari umstellen [--apply]                 alte Ablage (Lehrjahr-/Kategorie-Ordner) umstellen
akari init                                vorhandene Dateien als Bestand merken
akari user list|add NAME [--admin] [--ablage PFAD] [--anzeigename N]|passwd NAME|del NAME
```

Global: `--root PFAD` oder `--user NAME` (Ablage eines Kontos) und `--backend auto|abo|api` (nur für diesen Aufruf).

`ordnen` und `umstellen` zeigen ohne `--apply` nur den Plan. Vor `--apply` den Dienst stoppen. `akari ordnen --undo alle` nimmt alle Verschiebungen zurück.

## Umgebungsvariablen

| Variable | Standard | Bedeutung |
|---|---|---|
| `AKARI_ROOT` | `~/Dokumente/Berufsschule` | Ablage des ersten Kontos |
| `AKARI_DATA` | `~/.local/share/akari` | Konten, Sitzungsschlüssel, Einstellungen, Claude-Zugang |
| `AKARI_ABLAGEN` | `AKARI_DATA/ablagen` | Ordner für die Ablagen neuer Konten |
| `AKARI_BACKEND` | (Einstellung) | `auto`, `abo` oder `api`, überschreibt die Oberfläche |
| `AKARI_CLAUDE_BIN` | `claude` aus dem `PATH` | Pfad zu Claude Code |
| `AKARI_MODEL` | `claude-opus-5-5` | Modell für die API |
| `AKARI_ABO_MODEL` | `opus` | Modell-Alias für Claude Code |
| `AKARI_EFFORT` | `high` | `low` … `max` |
| `AKARI_REVIEW_EFFORT` | `medium` | Effort der Prüfrunde |
| `AKARI_VERIFY_ROUNDS` | `1` | Prüfrunden pro Blatt |
| `AKARI_RETRY_MINUTES` | `2,5,10,20,30,60` | Wartezeiten für automatische Neuversuche nach Verbindungsfehlern |
| `AKARI_SESSION_DAYS` | `30` | Gültigkeit einer Anmeldung |
| `AKARI_MAX_UPLOAD_MB` | `1024` | Größe pro hochgeladener Datei |
| `AKARI_MAX_UNZIP_MB` | `4096` | entpackter Inhalt pro ZIP (Schutz vor ZIP-Bomben) |
| `AKARI_PALETTE` | `~/.cache/hotaru/palette.json` | Hotaru-Farben |

## Aufbau des Codes

| Modul | Aufgabe |
|---|---|
| `web.py` | FastAPI-App: Start, Anmelde-Middleware, bindet die Router ein |
| `routes/` | Endpunkte: `auth`, `pages`, `accounts`, `claude`, `files`, `inbox`, `planer`; gemeinsame Helfer in `common.py` |
| `cli.py` | Kommandozeile `akari …` |
| `pipeline.py` | Warteschlange und Worker-Thread, Ablauf pro Datei |
| `claude_fill.py` | Ausfüllen über Abo (`claude -p`) oder API, Prüfrunden |
| `pdflayout.py`, `render.py` | Layout der Seiten auslesen, Antworten ins PDF zeichnen |
| `organize.py` | Vorschläge für Fach/Thema/Titel, Ablegen, Neuordnen mit Journal |
| `inbox.py` | Uploads (auch in Stücken) und ZIPs, Vorschau vor dem Ablegen |
| `library.py` | Pfade, Zustand (`.akari/state.json`), Dateibaum, ZIP- und Office-Umwandlung |
| `users.py`, `claude_login.py`, `settings.py` | Konten und Sitzungen, Claude-Zugang, Einstellungen |
| `watch.py`, `migrate.py`, `naming.py`, `viewer.py` | Ordner-Überwachung, Umstellung alter Ablagen, Namensschema, Seitenansicht |
| `faecher.py`, `noten.py`, `aufgaben.py` | Feste Fächerliste, Noten mit Gewichtung, Aufgaben (`.akari/*.json`); Endpunkte in `routes/planer.py` |
| `praesentation.py`, `summary.py` | Präsentationen und Vortragsvorbereitung mit Claude, Zusammenfassungen |

Jede Anfrage und jeder Auftrag läuft in der Ablage des jeweiligen Kontos (`library.use_root`, eine ContextVar), so bleiben die Konten getrennt. Aufträge werden nacheinander von einem einzigen Worker abgearbeitet.

## Entwicklung

```bash
.venv/bin/python -m pytest -q
```

Die Tests kosten nichts: Fake-Clients ersetzen die Claude API und Claude Code, und echte Konten, Einstellungen und Paletten werden nie berührt.
