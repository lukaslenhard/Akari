"""Einstellungen – alles über Umgebungsvariablen überschreibbar."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(os.environ.get("AKARI_ROOT", "~/Dokumente/Berufsschule")).expanduser().resolve()
BACKEND = os.environ.get("AKARI_BACKEND", "")  # auto | abo | api (leer = Einstellung aus der Oberfläche)
CLAUDE_BIN = os.environ.get("AKARI_CLAUDE_BIN", "")  # leer = `claude` aus dem PATH
ABO_MODEL = os.environ.get("AKARI_ABO_MODEL", "opus")  # Modell-Alias für Claude Code
MODEL = os.environ.get("AKARI_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("AKARI_EFFORT", "high")  # low | medium | high | xhigh | max
REVIEW_EFFORT = os.environ.get("AKARI_REVIEW_EFFORT", "medium")  # Prüfrunde braucht weniger Nachdenken als der Plan
VERIFY_ROUNDS = int(os.environ.get("AKARI_VERIFY_ROUNDS", "1"))
# Wartezeiten (Minuten) für automatische Neuversuche nach Verbindungsfehlern
RETRY_MINUTES = [float(x) for x in os.environ.get("AKARI_RETRY_MINUTES", "2,5,10,20,30,60").split(",") if x.strip()]
DATA = Path(os.environ.get("AKARI_DATA", "~/.local/share/akari")).expanduser().resolve()  # Konten, Sitzungsschlüssel, Einstellungen
PALETTE = Path(os.environ.get("AKARI_PALETTE", "~/.cache/hotaru/palette.json")).expanduser()  # Hotaru-Farben (live)
SESSION_DAYS = int(os.environ.get("AKARI_SESSION_DAYS", "30"))
ABLAGEN = os.environ.get("AKARI_ABLAGEN", "")  # Ordner für die Ablagen neuer Konten (leer = DATA/ablagen)
MAX_UPLOAD_MB = int(os.environ.get("AKARI_MAX_UPLOAD_MB", "1024"))  # pro hochgeladener Datei
MAX_UNZIP_MB = int(os.environ.get("AKARI_MAX_UNZIP_MB", "4096"))    # entpackter Inhalt pro ZIP
TRUSTED_PROXIES = set(os.environ.get("AKARI_TRUSTED_PROXIES", "127.0.0.1 ::1").split())  # nur diese dürfen CF-Connecting-IP setzen


def mb_text(mb: int) -> str:
    return f"{mb / 1024:g} GB" if mb >= 1024 else f"{mb} MB"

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
