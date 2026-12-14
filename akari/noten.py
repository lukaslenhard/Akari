"""Noten pro Ablage (.akari/noten.json): Noten 1–6 mit Tendenz, Notenarten mit Gewichtung, Schnitt je Fach.

Schnitt je Fach = Σ(Gewicht · Note) / Σ Gewicht. Gesamtschnitt = Mittel der Fach-Schnitte.
Tendenzen: „2+“ = 1,7 und „2-“ = 2,3; Kommazahlen („2,5“) gehen auch.
"""
from __future__ import annotations

import re
import secrets
import threading
import time
from pathlib import Path

from . import library as L
from .jsonio import read_json, write_json

_lock = threading.RLock()

STANDARD_ARTEN = [
    {"id": "schulaufgabe", "name": "Schulaufgabe", "gewicht": 2.0},
    {"id": "ex", "name": "Stegreifaufgabe / Ex", "gewicht": 1.0},
    {"id": "kurzarbeit", "name": "Kurzarbeit", "gewicht": 1.0},
    {"id": "muendlich", "name": "Mündlich", "gewicht": 1.0},
    {"id": "referat", "name": "Referat / Präsentation", "gewicht": 1.0},
]
_NOTE = re.compile(r"([1-6])\s*([+-])?")


def parse(text) -> float:
    """„2“, „2-“, „2+“, „2,3“ → Zahl zwischen 1 und 6."""
    s = str(text).strip().replace(",", ".")
    m = _NOTE.fullmatch(s)
    if m:
        v = int(m.group(1)) + {"+": -0.3, "-": 0.3, None: 0}[m.group(2)]
    else:
        try:
            v = float(s)
        except ValueError:
            raise ValueError(f"„{text}“ ist keine Note (1–6, z. B. 2, 2-, 2+ oder 2,5)")
    if not 1 <= v <= 6:
        if 0.7 <= v < 1:  # „1+“
            v = 1.0
        else:
            raise ValueError("Noten gehen von 1 bis 6")
    return round(v, 2)


def _file() -> Path:
    return L.state_dir() / "noten.json"


def _load() -> dict:
    d = read_json(_file())
    d.setdefault("arten", [dict(a) for a in STANDARD_ARTEN])
    d.setdefault("noten", [])
    return d


def _save(d: dict):
    write_json(_file(), d, private=False)


def _datum(s: str | None) -> str:
    s = (s or "").strip() or time.strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        raise ValueError("Datum bitte als JJJJ-MM-TT")
    return s


def schnitt(noten: list[dict], arten: list[dict]) -> float | None:
    gew = {a["id"]: float(a["gewicht"]) for a in arten}
    num = den = 0.0
    for n in noten:
        g = gew.get(n["art"], 1.0)
        num += g * n["wert"]
        den += g
    return round(num / den, 2) if den else None


def uebersicht() -> dict:
    with _lock:
        d = _load()
    faecher: dict[str, list[dict]] = {}
    for n in sorted(d["noten"], key=lambda n: (n["datum"], n["id"])):
        faecher.setdefault(n["fach"], []).append(n)
    je_fach = {f: schnitt(ns, d["arten"]) for f, ns in faecher.items()}
    werte = [v for v in je_fach.values() if v is not None]
    return {"arten": d["arten"], "noten": d["noten"], "schnitt": je_fach,
            "gesamt": round(sum(werte) / len(werte), 2) if werte else None}


def _fields(d: dict, data: dict, base: dict) -> dict:
    out = dict(base)
    if "fach" in data:
        if not str(data["fach"]).strip():
            raise ValueError("Fach fehlt")
        out["fach"] = str(data["fach"]).strip()
    if "note" in data:
        out["wert"] = parse(data["note"])
        out["anzeige"] = str(data["note"]).strip().replace(".", ",")
    if "art" in data:
        if data["art"] not in {a["id"] for a in d["arten"]}:
            raise ValueError("unbekannte Notenart")
        out["art"] = data["art"]
    if "datum" in data:
        out["datum"] = _datum(data["datum"])
    for k in ("titel", "notiz"):
        if k in data:
            out[k] = str(data[k] or "").strip()[:200]
    return out


def eintragen(data: dict) -> dict:
    with _lock:
        d = _load()
        if "note" not in data or "fach" not in data:
            raise ValueError("Fach und Note angeben")
        n = _fields(d, {"art": d["arten"][0]["id"], "datum": "", "titel": "", "notiz": ""} | data,
                    {"id": secrets.token_hex(4)})
        d["noten"].append(n)
        _save(d)
        return n


def aendern(nid: str, data: dict) -> dict:
    with _lock:
        d = _load()
        for i, n in enumerate(d["noten"]):
            if n["id"] == nid:
                d["noten"][i] = _fields(d, data, n)
                _save(d)
                return d["noten"][i]
    raise KeyError(nid)


def loeschen(nid: str):
    with _lock:
        d = _load()
        rest = [n for n in d["noten"] if n["id"] != nid]
        if len(rest) == len(d["noten"]):
            raise KeyError(nid)
        d["noten"] = rest
        _save(d)


def arten_setzen(arten: list[dict]) -> list[dict]:
    """Ganze Liste der Notenarten ersetzen; eine benutzte Art darf nicht verschwinden."""
    with _lock:
        d = _load()
        out, seen = [], set()
        for a in arten:
            name = str(a.get("name", "")).strip()[:60]
            if not name:
                raise ValueError("Jede Notenart braucht einen Namen")
            try:
                g = float(str(a.get("gewicht", 1)).replace(",", "."))
            except ValueError:
                raise ValueError(f"Gewichtung von „{name}“ ist keine Zahl")
            if not 0 < g <= 10:
                raise ValueError("Gewichtung zwischen 0 und 10")
            aid = str(a.get("id") or "").strip() or re.sub(r"\W+", "-", name.lower()).strip("-") or secrets.token_hex(3)
            while aid in seen:
                aid += "-" + secrets.token_hex(2)
            seen.add(aid)
            out.append({"id": aid, "name": name, "gewicht": g})
        if not out:
            raise ValueError("Mindestens eine Notenart")
        used = {n["art"] for n in d["noten"]} - seen
        if used:
            names = ", ".join(a["name"] for a in d["arten"] if a["id"] in used) or ", ".join(used)
            raise ValueError(f"Noch benutzt: {names} – erst die Noten ändern")
        d["arten"] = out
        _save(d)
        return out


def fach_umbenannt(old: str, new: str):
    with _lock:
        d = _load()
        if any(n["fach"] == old for n in d["noten"]):
            for n in d["noten"]:
                if n["fach"] == old:
                    n["fach"] = new
            _save(d)
