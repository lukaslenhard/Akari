"""Einstellungen – alles über Umgebungsvariablen überschreibbar."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(os.environ.get("SCHULABLAGE_ROOT", "~/Dokumente/Berufsschule")).expanduser().resolve()
MODEL = os.environ.get("SCHULABLAGE_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("SCHULABLAGE_EFFORT", "high")  # low | medium | high | xhigh | max
VERIFY_ROUNDS = int(os.environ.get("SCHULABLAGE_VERIFY_ROUNDS", "2"))
TOKEN = os.environ.get("SCHULABLAGE_TOKEN", "")  # leer = kein Login (nur für localhost!)

STATE_DIRNAME = ".schulablage"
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
