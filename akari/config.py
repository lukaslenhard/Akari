"""Einstellungen – alles über Umgebungsvariablen überschreibbar."""
from __future__ import annotations

import os
from pathlib import Path


def _load_env_file():
    """~/.config/akari.env (wie beim systemd-Dienst) auch für die Kommandozeile lesen; echte Umgebungsvariablen gehen vor."""
    f = Path(os.environ.get("AKARI_ENV_FILE", "~/.config/akari.env")).expanduser()
    try:
        lines = f.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()

ROOT = Path(os.environ.get("AKARI_ROOT", "~/Dokumente/Berufsschule")).expanduser().resolve()
BACKEND = os.environ.get("AKARI_BACKEND", "")  # auto | abo | api (leer = Einstellung aus der Oberfläche)
CLAUDE_BIN = os.environ.get("AKARI_CLAUDE_BIN", "")  # leer = `claude` aus dem PATH
ABO_MODEL = os.environ.get("AKARI_ABO_MODEL", "opus")  # Modell-Alias für Claude Code
MODEL = os.environ.get("AKARI_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("AKARI_EFFORT", "high")  # low | medium | high | xhigh | max
VERIFY_ROUNDS = int(os.environ.get("AKARI_VERIFY_ROUNDS", "2"))
# Wartezeiten (Minuten) für automatische Neuversuche nach Verbindungsfehlern
RETRY_MINUTES = [float(x) for x in os.environ.get("AKARI_RETRY_MINUTES", "2,5,10,20,30,60").split(",") if x.strip()]
DATA = Path(os.environ.get("AKARI_DATA", "~/.local/share/akari")).expanduser().resolve()  # Konten, Sitzungsschlüssel, Einstellungen
PALETTE = Path(os.environ.get("AKARI_PALETTE", "~/.cache/hotaru/palette.json")).expanduser()  # Hotaru-Farben (live)
SESSION_DAYS = int(os.environ.get("AKARI_SESSION_DAYS", "30"))
DATABASE_URL = os.environ.get("AKARI_DATABASE_URL", "")  # PostgreSQL, z. B. postgresql://akari:PASSWORT@127.0.0.1:5432/akari
COOKIE_SECURE = os.environ.get("AKARI_COOKIE_SECURE", "") in ("1", "true", "yes")  # hinter HTTPS-Proxy einschalten

STATE_DIRNAME = ".akari"
ORIGINALE = "Originale"
FILLED_MARK = "_ausgefuellt"
FILLABLE = {".pdf"}
CONVERTIBLE = {".docx", ".doc", ".odt", ".rtf", ".pptx", ".odp"}  # via LibreOffice → PDF
ARCHIVES = {".zip"}

BLUE = (0.05, 0.25, 0.8)

_FONT_DIRS = ["/usr/share/fonts/TTF", "/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu",
              "/Library/Fonts", "C:/Windows/Fonts"]


def font(name: str) -> str | None:
    for d in _FONT_DIRS:
        p = Path(d) / name
        if p.exists():
            return str(p)
    return None


FONT_REG = font("DejaVuSans.ttf")
FONT_BOLD = font("DejaVuSans-Bold.ttf")
FONT_MONO = font("DejaVuSansMono.ttf")
