# Akari 灯

Schulablage für Berufsschüler aus dem Hotaru-Universum: Akari (灯, „Licht“) ordnet Unterrichtsdateien nach **Fach und Thema** und füllt **Arbeitsblätter automatisch mit Claude aus** (Antworten in Blau, Lösungen ein- und ausblendbar). Mehrere Schüler melden sich an; jede Person hat ihre eigene Ablage.

## Ablage

```
<Fach>/NN_Thema/NN_Titel_ausgefuellt.pdf     ← ausgefülltes Arbeitsblatt
<Fach>/NN_Thema/NN_Titel.pdf                 ← Skript, Material, offenes Blatt …
<Fach>/Originale/NN_Thema/NN_Titel.pdf       ← leeres Original eines ausgefüllten Blatts
Eingang/                                     ← einfach Dateien hineinlegen – werden automatisch einsortiert
```

- Ein Fach ist nur nach **Themen** (Unterrichtseinheiten) unterteilt. Die **Art** jeder Datei (Arbeitsblatt, Skript, Material) und das **Lehrjahr** eines Themas stehen in der Datenbank und erscheinen in der Oberfläche als Markierung.
- Namen sind einheitlich: `NN_` fortlaufend, Wörter mit `_`, ohne Sonderzeichen, Lehrerkürzel oder Versionen.
- Ordner, die kein Fach sind (z. B. `Riedenburg`), stehen in den Einstellungen der Ablage (Datenbank) unter `ausgenommen` und werden nie angefasst.

## Oberfläche

- **＋ Dateien / Drag & Drop**: Dateien ins Fenster ziehen. Claude schlägt **Fach, Thema, Art und Titel** vor, und Akari zeigt, wo die Datei landet (`ITS › 06 IPv4 und Subnetting › 05_Subnetting_Übung.pdf`). Alles lässt sich ändern, auch ein neues Fach oder Thema mit Lehrjahr. Danach **Einordnen** oder **Ausfüllen** (einordnen und Lösungen eintragen lassen). ZIPs werden entpackt und einzeln angeboten.
- **Fach → Themen**: jede Datei mit Art und Status, **Ausfüllen** für offene Arbeitsblätter und **✎** zum Ändern von Fach, Thema, Art oder Titel (Originale wandern mit).
- **Viewer**: Seiten direkt im Browser, auch Word und LibreOffice. Bei ausgefüllten Blättern blendet der Schalter **Lösungen** die Antworten aus und zeigt das leere Original.
- **Konten** (Menü oben rechts): Admins legen Schüler an und setzen Passwörter. Alle können ihr Passwort ändern.
- **Design**: Farben und Logo kommen live aus Hotaru (`~/.cache/hotaru/palette.json`, `~/.config/hotaru/templates/logo.svg`). Ändert `hotaru-theme` die Palette, zieht Akari innerhalb von 30 s nach.

## Konten

- Das **erste Konto** legt man unter http://localhost:8765/setup an. Es wird Admin und bekommt die vorhandene Ablage (`AKARI_ROOT`, Standard `~/Dokumente/Berufsschule`).
- Weitere Konten bekommen eine eigene leere Ablage unter `~/.local/share/akari/ablagen/<name>`.
- Konten liegen in der PostgreSQL-Datenbank, Passwörter nur als scrypt-Hash. Sitzungen sind signierte Cookies und werden ungültig, wenn sich das Passwort ändert.
- Auf der Kommandozeile: `akari user list|add NAME [--admin] [--ablage PFAD]|passwd NAME|del NAME`. Das Passwort wird verdeckt abgefragt.
- ⚠️ Alle Konten füllen über den Claude-Zugang dieses Rechners aus (Abo bzw. API-Konto des Admins).

## Ausfüllen: Abo oder API

| Backend | Wie | Kosten |
|---|---|---|
| **abo** | Claude Code headless (`claude -p`) | keine Extrakosten, zählt gegen die Abo-Grenzen |
| **api** | Anthropic SDK (`ant auth login` oder API-Key) | nach Verbrauch, grob 0,20–0,50 $ pro Blatt |
| **auto** (Standard) | erst Abo, bei Problemen die API | – |

Umschalten (nur Admins) oben in der Oberfläche oder mit `akari backend abo|api|auto`. Gilt für alle Konten.

Ablauf pro Blatt (`akari/claude_fill.py`):
1. Seitenbilder mit Raster und exakte Layoutliste gehen an Claude.
2. Claude liefert Einträge per Structured Output.
3. Akari legt die Einträge blau über das Original.
4. Bis zu 2 Prüfrunden mit den gerenderten Seiten.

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

## Datenbank

Akari nutzt **eine PostgreSQL-Datenbank** für alles Verwaltende: Konten, Ablagen und ihre Einstellungen, Status und Art jeder Datei, Themen (Lehrjahr), wartende Uploads im Drop-Fenster und globale Einstellungen. Die Dateien selbst bleiben im Dateisystem.

- Verbindung über `AKARI_DATABASE_URL`, z. B. `postgresql://akari:PASSWORT@localhost:5432/akari`. Ohne sie startet Akari nicht.
- Tabellen legt Akari beim Start selbst an.
- Alte JSON-Dateien (`users.json`, `settings.json`, `.akari/state.json`, `.akari/ablage.json`, Drop-Fenster) werden beim ersten Start übernommen und in `*.importiert` umbenannt.
- `akari db` zeigt Verbindung und Zeilenzahl.
- Sicherung: `docker compose exec db pg_dump -U akari akari > akari.sql`

## Hosten mit Docker

```bash
git clone https://github.com/lukaslenhard/Akari.git && cd Akari
cp .env.example .env          # POSTGRES_PASSWORD setzen, AKARI_ABLAGE auf den Ordner zeigen lassen, Claude-Zugang eintragen
docker compose up -d --build
# → http://SERVER:8765/setup  (erstes Konto = Admin)
```

- Zwei Container: `db` (PostgreSQL 17, Daten im Volume `db-data`) und `akari` (App + Ordner-Überwachung, LibreOffice für Office-Dateien).
- `AKARI_ABLAGE` wird zur Ablage des ersten Kontos; weitere Konten landen im Volume `akari-data`.
- Ausfüllen im Container: `CLAUDE_CODE_OAUTH_TOKEN` (Abo, Token von `claude setup-token`) und/oder `ANTHROPIC_API_KEY` (API).
- Ohne Claude Code baut das Image schneller und kleiner: `AKARI_WITH_CLAUDE_CODE=0` in `.env`.
- Über das Internet nur hinter HTTPS (Caddy, Traefik, Tailscale …) und dann `AKARI_COOKIE_SECURE=true`.
- Status: `docker compose ps` (Healthcheck über `/healthz`, prüft auch die Datenbank), Logs: `docker compose logs -f akari`.

## Einrichtung ohne Docker (systemd)

```bash
cd ~/Projekte/akari
python3 -m venv .venv && .venv/bin/pip install -e '.[dev,postgres]'
cp .env.example .env && $EDITOR .env && docker compose up -d db       # nur die Datenbank
echo "AKARI_DATABASE_URL=postgresql://akari:PASSWORT@127.0.0.1:5432/akari" >> ~/.config/akari.env
cp contrib/akari.service ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now akari
xdg-open http://localhost:8765/setup
```

## Befehle

```
akari app | serve [--host H] [--watch] | watch
akari fill DATEI… [--force]          akari scan [--all] [--dry]        akari status [-v]
akari backend [auto|abo|api]         akari user …                      akari db
akari ordnen [FACH…] [--apply] [--undo [letzte|alle]]   ganzes Fach von Claude neu in Themen ordnen lassen
akari umstellen [--apply]            alte Ablage (Lehrjahr-/Kategorie-Ordner) auf dieses Schema bringen
```

Global: `--root PFAD` oder `--user NAME` (Ablage eines Kontos), `--backend …`. Vor `ordnen --apply` und `umstellen --apply` den Dienst stoppen (`systemctl --user stop akari`). Alle Verschiebungen landen als Journal in `.akari/journal/` und lassen sich mit `akari ordnen --undo alle` zurücknehmen.

## Umgebungsvariablen

`AKARI_DATABASE_URL` (Pflicht, PostgreSQL; die Kommandozeile liest sie wie der Dienst aus `~/.config/akari.env`, andere Datei über `AKARI_ENV_FILE`), `AKARI_RETRY_MINUTES`, `AKARI_ROOT` (Ablage des ersten Kontos), `AKARI_DATA` (weitere Ablagen und Sitzungsschlüssel, Standard `~/.local/share/akari`), `AKARI_COOKIE_SECURE`, `AKARI_PALETTE`, `AKARI_BACKEND`, `AKARI_MODEL` (`claude-opus-5-5`), `AKARI_ABO_MODEL` (`opus`), `AKARI_EFFORT` (`high`), `AKARI_VERIFY_ROUNDS` (`2`), `AKARI_SESSION_DAYS` (`30`).

## Tests

Die Tests brauchen eine eigene PostgreSQL-Datenbank mit „test“ im Namen. Sie wird vor jedem Test geleert; ohne sie werden die Tests übersprungen.

```bash
docker compose up -d db && docker compose exec db createdb -U akari akari_test
AKARI_TEST_DATABASE_URL=postgresql://akari:PASSWORT@127.0.0.1:5432/akari_test .venv/bin/python -m pytest -q
```

Die Tests kosten nichts: Fake-Clients ersetzen die Claude API und Claude Code, und echte Konten, Einstellungen und Paletten werden nie berührt.
