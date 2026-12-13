"""Löschen in den Papierkorb (.akari/papierkorb/<id>/) – mit Rückgängig.

Ein Eintrag der Oberfläche kann mehrere Dateien umfassen: ausgefüllte Version + leeres Original.
Jeder Papierkorb-Ordner enthält die Dateien unter ihrem alten relativen Pfad und eine inhalt.json
(Pfade + gespeicherter Status), damit „Rückgängig“ alles wieder an seinen Platz legt.
"""
from __future__ import annotations

import json
import secrets
import shutil
import time
from pathlib import Path

from . import library as L

MANIFEST = "inhalt.json"


def _dir() -> Path:
    return L.state_dir() / "papierkorb"


def members(p: Path) -> list[Path]:
    """Alles, was zu diesem Eintrag gehört (ausgefüllt → auch die Originale)."""
    out = [p]
    if p.is_file() and L.is_filled(p):
        out += [o for o in L.originals_for(p) if o.exists()]
    return out


def delete(p: Path, busy: set[str] = frozenset()) -> dict:
    """Datei/Ordner (und zugehörige Originale) in den Papierkorb legen."""
    p = p.resolve()
    if p == L.root() or not p.exists() or L.is_hidden(p):
        raise ValueError("Das kann nicht gelöscht werden")
    if p.is_dir() and p.parent == L.root():
        raise ValueError("Ganze Fächer lassen sich hier nicht löschen")
    items = members(p)
    rels = [L.rel(x) for x in items]
    if any(r in busy for r in rels):
        raise ValueError("Die Datei wird gerade bearbeitet – bitte warten")
    state = L.State()
    tid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    td = _dir() / tid
    saved = {}
    for x, r in zip(items, rels):
        dst = td / "dateien" / r
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(x), dst)
        # Status der Datei und aller Einträge darunter (bei Ordnern) merken und entfernen
        for k, v in state.files().items():
            if k == r or k.startswith(r + "/"):
                saved[k] = v
                state.pop(k)
    (td / MANIFEST).write_text(json.dumps({"id": tid, "zeit": time.strftime("%Y-%m-%d %H:%M"), "pfade": rels,
                                           "status": saved}, ensure_ascii=False, indent=1), encoding="utf-8")
    for x in items:
        L.remove_empty_dirs(x.parent)
    return {"id": tid, "pfade": rels}


def restore(tid: str) -> list[str]:
    """Papierkorb-Eintrag zurücklegen (nur wenn am alten Platz nichts Neues liegt)."""
    if not tid or "/" in tid or tid.startswith("."):
        raise ValueError("unbekannter Papierkorb-Eintrag")
    td = _dir() / tid
    mf = td / MANIFEST
    if not mf.exists():
        raise ValueError("Dieser Eintrag ist nicht mehr im Papierkorb")
    data = json.loads(mf.read_text(encoding="utf-8"))
    for r in data["pfade"]:
        if (L.root() / r).exists():
            raise ValueError(f"Am alten Platz liegt schon wieder etwas: {r}")
    for r in data["pfade"]:
        dst = L.root() / r
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(td / "dateien" / r), dst)
    if data["status"]:
        L.State().set_many(data["status"])
    shutil.rmtree(td, ignore_errors=True)
    return data["pfade"]
