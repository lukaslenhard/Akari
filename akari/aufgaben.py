"""Aufgaben mit Deadline pro Ablage (.akari/aufgaben.json) – optional mit Fach und verknüpfter Datei."""
from __future__ import annotations

import re
import secrets
import threading
import time
from pathlib import Path

from . import library as L
from .jsonio import read_json, write_json

_lock = threading.RLock()


def _file() -> Path:
    return L.state_dir() / "aufgaben.json"


def _load() -> list[dict]:
    return read_json(_file(), default={"aufgaben": []}).get("aufgaben", [])


def _save(items: list[dict]):
    write_json(_file(), {"aufgaben": items}, private=False)


def _key(a: dict):
    """Offene zuerst, nach Fälligkeit (ohne Datum ans Ende); erledigte zuletzt, neueste oben."""
    if a["erledigt"]:
        return (1, "", "-" + (a.get("erledigt_am") or ""))
    return (0, a.get("faellig") or "9999-99-99", a.get("erstellt", ""))


def alle() -> list[dict]:
    with _lock:
        return sorted(_load(), key=_key)


def _fields(data: dict, base: dict) -> dict:
    out = dict(base)
    if "titel" in data:
        t = str(data["titel"] or "").strip()
        if not t:
            raise ValueError("Titel fehlt")
        out["titel"] = t[:200]
    if "faellig" in data:
        f = (data["faellig"] or "").strip()
        if f and not re.fullmatch(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?", f):
            raise ValueError("Fälligkeit bitte als JJJJ-MM-TT (optional mit Uhrzeit)")
        out["faellig"] = f or None
    if "fach" in data:
        out["fach"] = (data["fach"] or "").strip() or None
    if "notiz" in data:
        out["notiz"] = str(data["notiz"] or "").strip()[:2000]
    if "datei" in data:
        rel = (data["datei"] or "").strip() or None
        if rel:
            L.safe_path(rel)  # ValueError, wenn außerhalb der Ablage
        out["datei"] = rel
    if "erledigt" in data:
        done = bool(data["erledigt"])
        if done and not out.get("erledigt"):
            out["erledigt_am"] = time.strftime("%Y-%m-%d %H:%M")
        if not done:
            out["erledigt_am"] = None
        out["erledigt"] = done
    return out


def anlegen(data: dict) -> dict:
    with _lock:
        a = _fields({"faellig": None, "fach": None, "notiz": "", "datei": None, "erledigt": False} | data,
                    {"id": secrets.token_hex(4), "erstellt": time.strftime("%Y-%m-%d %H:%M"), "erledigt_am": None})
        items = _load()
        items.append(a)
        _save(items)
        return a


def aendern(aid: str, data: dict) -> dict:
    with _lock:
        items = _load()
        for i, a in enumerate(items):
            if a["id"] == aid:
                items[i] = _fields(data, a)
                _save(items)
                return items[i]
    raise KeyError(aid)


def loeschen(aid: str):
    with _lock:
        items = _load()
        rest = [a for a in items if a["id"] != aid]
        if len(rest) == len(items):
            raise KeyError(aid)
        _save(rest)


def fach_umbenannt(old: str, new: str):
    with _lock:
        items = _load()
        hit = False
        for a in items:
            if a.get("fach") == old:
                a["fach"], hit = new, True
            if a.get("datei") and (a["datei"] == old or a["datei"].startswith(old + "/")):
                a["datei"], hit = new + a["datei"][len(old):], True
        if hit:
            _save(items)


def datei_verschoben(pairs: list[list[str]]):
    """Verknüpfte Dateien mitziehen, wenn Akari sie verschiebt."""
    with _lock:
        items = _load()
        moves = dict(map(tuple, pairs))
        hit = False
        for a in items:
            if a.get("datei") in moves:
                a["datei"], hit = moves[a["datei"]], True
        if hit:
            _save(items)
