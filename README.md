# Akari 灯

Schulablage für Berufsschüler aus dem Hotaru-Universum: Akari (灯, „Licht“) ordnet Unterrichtsdateien nach **Fach und Thema** und füllt **Arbeitsblätter automatisch mit Claude aus** (Antworten in Blau, Lösungen ein- und ausblendbar). Mehrere Schüler melden sich an; jede Person hat ihre eigene Ablage.

## Ablage

```
<Fach>/NN_Thema/NN_Titel_ausgefuellt.pdf     ← ausgefülltes Arbeitsblatt
<Fach>/NN_Thema/NN_Titel.pdf                 ← Skript, Material, offenes Blatt …
<Fach>/Originale/NN_Thema/NN_Titel.pdf       ← leeres Original eines ausgefüllten Blatts
Eingang/                                     ← einfach Dateien hineinlegen – werden automatisch einsortiert
```

- Ein Fach ist nur nach **Themen** (Unterrichtseinheiten) unterteilt. Die **Art** jeder Datei (Arbeitsblatt, Skript, Material) und das **Lehrjahr** eines Themas stehen in `.akari/state.json` und erscheinen in der Oberfläche als Markierung.
- Namen sind einheitlich: `NN_` fortlaufend, Wörter mit `_`, ohne Sonderzeichen, Lehrerkürzel oder Versionen.
- Ordner, die kein Fach sind (z. B. `Riedenburg`), stehen in `.akari/ablage.json` unter `ausgenommen` und werden nie angefasst.

## Oberfläche

- **＋ Dateien / Drag & Drop**: Dateien ins Fenster ziehen. Claude schlägt **Fach, Thema, Art und Titel** vor, und Akari zeigt, wo die Datei landet (`ITS › 06 IPv4 und Subnetting › 05_Subnetting_Übung.pdf`). Alles lässt sich ändern, auch ein neues Fach oder Thema mit Lehrjahr. Danach **Einordnen** oder **Ausfüllen** (einordnen und Lösungen eintragen lassen). ZIPs werden entpackt und einzeln angeboten.
- **Fach → Themen**: jede Datei mit Art und Status, **Ausfüllen** für offene Arbeitsblätter und **✎** zum Ändern von Fach, Thema, Art oder Titel (Originale wandern mit).
- **Viewer**: Seiten direkt im Browser, auch Word und LibreOffice. Bei ausgefüllten Blättern blendet der Schalter **Lösungen** die Antworten aus und zeigt das leere Original.
- **Konten** (Menü oben rechts): Admins legen Schüler an und setzen Passwörter. Alle können ihr Passwort ändern.
- **Design**: Farben und Logo kommen live aus Hotaru (`~/.cache/hotaru/palette.json`, `~/.config/hotaru/templates/logo.svg`). Ändert `hotaru-theme` die Palette, zieht Akari innerhalb von 30 s nach.

## Konten

- Das **erste Konto** legt man unter http://localhost:8765/setup an. Es wird Admin und bekommt die vorhandene Ablage (`AKARI_ROOT`, Standard `~/Dokumente/Berufsschule`).
- Weitere Konten bekommen eine eigene leere Ablage unter `~/.local/share/akari/ablagen/<name>`.
- Konten liegen in `~/.local/share/akari/users.json`, Passwörter nur als scrypt-Hash. Sitzungen sind signierte Cookies und werden ungültig, wenn sich das Passwort ändert.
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

## Einrichtung

```bash
cd ~/Projekte/akari
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
cp contrib/akari.service ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now akari
xdg-open http://localhost:8765/setup
```

## Befehle

```
akari app | serve [--host H] [--watch] | watch
akari fill DATEI… [--force]          akari scan [--all] [--dry]        akari status [-v]
akari backend [auto|abo|api]         akari user …
akari ordnen [FACH…] [--apply] [--undo [letzte|alle]]   ganzes Fach von Claude neu in Themen ordnen lassen
akari umstellen [--apply]            alte Ablage (Lehrjahr-/Kategorie-Ordner) auf dieses Schema bringen
```

Global: `--root PFAD` oder `--user NAME` (Ablage eines Kontos), `--backend …`. Vor `ordnen --apply` und `umstellen --apply` den Dienst stoppen (`systemctl --user stop akari`). Alle Verschiebungen landen als Journal in `.akari/journal/` und lassen sich mit `akari ordnen --undo alle` zurücknehmen.

## Umgebungsvariablen

`AKARI_ROOT` (Ablage des ersten Kontos), `AKARI_DATA` (Konten, Standard `~/.local/share/akari`), `AKARI_PALETTE`, `AKARI_BACKEND`, `AKARI_MODEL` (`claude-opus-5-5`), `AKARI_ABO_MODEL` (`opus`), `AKARI_EFFORT` (`high`), `AKARI_VERIFY_ROUNDS` (`2`), `AKARI_SESSION_DAYS` (`30`), `AKARI_ABLAGEN` (Ordner für die Ablagen neuer Konten, Standard `AKARI_DATA/ablagen`), `AKARI_MAX_UPLOAD_MB` (`1024`), `AKARI_MAX_UNZIP_MB` (`4096`).

## Tests

```bash
.venv/bin/python -m pytest -q
```

Die Tests kosten nichts: Fake-Clients ersetzen die Claude API und Claude Code, und echte Konten, Einstellungen und Paletten werden nie berührt.
