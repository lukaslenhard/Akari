"""Einheitliches Namensschema.

  <Fach>/NN_Thema/NN_Titel[_ausgefuellt].ext        ← alle Dateien eines Themas zusammen
  <Fach>/Originale/NN_Thema/NN_Titel.ext            ← leere Originale ausgefüllter Blätter
  Eingang/                                          ← neue Dateien, werden automatisch einsortiert

Die Art (Arbeitsblatt, Skript, Material) steht nicht im Ordner, sondern im Status (Datenbank, Tabelle dateien).
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

ARTEN = {"arbeitsblatt": "Arbeitsblatt", "skript": "Skript", "material": "Material"}
EINGANG = "Eingang"
_NUM = re.compile(r"^(\d{2,3})_(.+)$")


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def clean(title: str, maxlen: int = 60) -> str:
    """'IPv4 Subnetting – Zusatzaufgaben' → 'IPv4_Subnetting_Zusatzaufgaben' – ohne Sonder- und Leerzeichen."""
    s = nfc(title).strip()
    s = re.sub(r"[\\/:*?\"<>|#%{}$!'`@=]+", " ", s)
    s = re.sub(r"[\s\-–—,;+]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_.")
    if len(s) > maxlen:
        cut = s[:maxlen]
        s = cut.rsplit("_", 1)[0] if "_" in cut[maxlen // 2:] else cut
    return s or "Ohne_Titel"


def number_of(name: str) -> int | None:
    m = _NUM.match(nfc(name))
    return int(m.group(1)) if m else None


def strip_number(name: str) -> str:
    m = _NUM.match(nfc(name))
    return m.group(2) if m else nfc(name)


def display(name: str) -> str:
    """'04_IPv4_Subnetting' → 'IPv4 Subnetting'"""
    return strip_number(name).replace("_", " ")


def is_topic(name: str) -> bool:
    return number_of(name) is not None


def next_number(*dirs: Path) -> int:
    """Nächste freie Nummer über alle Einträge (Dateien und Ordner) der angegebenen Ordner."""
    nums = [0]
    for d in dirs:
        if d.is_dir():
            for e in d.iterdir():
                n = number_of(e.name)
                if n is not None:
                    nums.append(n)
    return max(nums) + 1


def numbered(n: int, title: str, suffix: str = "") -> str:
    return f"{n:02d}_{clean(title)}{suffix}"
