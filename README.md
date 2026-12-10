# Schulablage

Verwaltet die Berufsschuldateien (`~/Dokumente/Berufsschule`) und füllt **neu hinzugefügte Arbeitsblätter automatisch mit Claude aus**. Es gibt die gleiche Logik in zwei Formen:

| | Web-App | Lokaler Client |
|---|---|---|
| Start | `schulablage serve` | `schulablage app` (Oberfläche + Überwachung) · `schulablage watch` (ohne Oberfläche) · `fill` / `scan` / `status` |
| Neue Dateien | Upload im Browser (Drag & Drop, auch ZIP/Word) | einfach in den Berufsschulordner kopieren – wird erkannt |
| Gedacht für | Zugriff aus dem Netz (z. B. Handy, Server/NAS), mit Zugangsschlüssel | den eigenen Rechner |

## Ablage-Konvention

```
<n>. Lehrjahr/<Fach>/<Thema>/Blatt_ausgefuellt.pdf      ← ausgefüllt (Antworten in Blau)
<n>. Lehrjahr/<Fach>/Originale/<Thema>/Blatt.pdf        ← leeres Original, unverändert
```

* Word/LibreOffice-Dateien werden mit LibreOffice in PDF umgewandelt, ausgefüllt wird das PDF.
* ZIPs werden sicher in einen gleichnamigen Ordner entpackt (die ZIP bleibt liegen), der Inhalt wird ausgefüllt.
* Infomaterial (Folien, Musterlösungen, Belegsätze …) erkennt Claude und lässt es als „kein Arbeitsblatt“ liegen.
* Beim **ersten Start** werden alle schon vorhandenen Dateien als *Bestand* gemerkt und nicht automatisch angefasst. Einzelne kann man in der Oberfläche oder mit `schulablage fill` trotzdem ausfüllen lassen; `schulablage scan --all` nimmt sich den ganzen Bestand vor.
* „Neu ausfüllen“ sichert die vorherige Version in `.schulablage/backup/`.

## Wie Claude ausfüllt

Für jede Datei steuert der Code drei Schritte (`schulablage/claude_fill.py`):

1. **Plan:** Claude bekommt jede Seite als Bild mit Koordinatenraster und dazu eine exakte Layoutliste. Darin stehen Textzeilen, Schreiblinien, Tabellengitter und Ankreuzkästchen mit PDF-Koordinaten. Claude antwortet per *Structured Output* mit den Einträgen: Text in Zellen, Text auf Linien, Kreuze, Kreise, Verbindungslinien und ggf. ein angehängtes Lösungsblatt.
2. **Rendern:** Die Einträge werden blau über das Original gelegt (PyMuPDF, DejaVu Sans). Text wird umbrochen und bei Bedarf verkleinert.
3. **Prüfen:** Die gerenderten Seiten gehen zurück an Claude. Überdeckt etwas gedruckten Text, ist etwas abgeschnitten oder falsch, kommt eine korrigierte Liste. Das wiederholt sich höchstens `SCHULABLAGE_VERIFY_ROUNDS`-mal, Standard ist 2.

Modell: `claude-opus-5-5` mit adaptivem Denken, `effort: high` und Prompt-Caching. Lehnt Claude eine Anfrage aus Sicherheitsgründen ab, übernimmt per Server-Fallback ein Ersatzmodell (`fallbacks: "default"`). Alles Wichtige (Pläne, Hinweise, Tokenverbrauch) landet in `.schulablage/` im Berufsschulordner.

**Kosten:** Über die API wird nach Verbrauch abgerechnet, grob **0,20–0,50 $ pro 2–4-seitigem Blatt** und etwa **1–2 $ für ein 20-seitiges Skript**. Die geschätzten Kosten jedes Blatts stehen in der Oberfläche.

## Einrichtung

```bash
cd ~/Projekte/schulablage
python3 -m venv .venv && .venv/bin/pip install -e .
ant auth login        # Anmeldung im Browser (Claude-Console-Konto) – oder: export ANTHROPIC_API_KEY=…
.venv/bin/schulablage app
```

`schulablage app` öffnet http://localhost:8765 und überwacht den Ordner.

### Als Dienst im Hintergrund (Autostart)

```bash
mkdir -p ~/.config/systemd/user
cp contrib/schulablage.service ~/.config/systemd/user/
echo 'ANTHROPIC_API_KEY=sk-ant-…' > ~/.config/schulablage.env && chmod 600 ~/.config/schulablage.env   # falls kein ant-Login
systemctl --user daemon-reload && systemctl --user enable --now schulablage
journalctl --user -u schulablage -f     # Log ansehen
```

### Als Web-App im Netz

```bash
export SCHULABLAGE_TOKEN=$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))')
schulablage serve --host 0.0.0.0 --port 8765 --watch
```

Ohne `SCHULABLAGE_TOKEN` startet `serve` nur auf localhost. Für Zugriff von außerhalb des Heimnetzes gehört ein HTTPS-Reverse-Proxy davor, z. B. Caddy oder Tailscale.

## Befehle

```
schulablage app                 lokale App (Browser + Überwachung)
schulablage serve [--host H] [--watch]
schulablage watch               nur Überwachung, ohne Oberfläche
schulablage fill DATEI… [--force]
schulablage scan [--all] [--dry]
schulablage status [-v]
schulablage init                vorhandene Dateien als Bestand merken
```

Global: `--root PFAD` (oder `SCHULABLAGE_ROOT`).

## Einstellungen (Umgebungsvariablen)

| Variable | Standard | |
|---|---|---|
| `SCHULABLAGE_ROOT` | `~/Dokumente/Berufsschule` | Berufsschulordner |
| `SCHULABLAGE_MODEL` | `claude-opus-5-5` | Claude-Modell |
| `SCHULABLAGE_EFFORT` | `high` | `low` … `max`: Gründlichkeit vs. Kosten |
| `SCHULABLAGE_VERIFY_ROUNDS` | `2` | Prüfrunden nach dem ersten Rendern |
| `SCHULABLAGE_TOKEN` | – | Zugangsschlüssel für die Web-App |

## Tests

```bash
.venv/bin/pip install -e '.[dev]' && .venv/bin/python -m pytest -q
```

Die Tests ersetzen die Claude-API durch einen Fake-Client und kosten nichts.
